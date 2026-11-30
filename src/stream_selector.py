"""Smart stream selection: rank an addon's streams against the profile's preferences.

Pure logic (no GTK, no network). Everything comes from what the addon wrote in the stream's
name/title/description and ``behaviorHints``; anything that text doesn't say is *unknown* and is
ranked as unknown, never assumed.

Stored per profile:
- ``smart_playback``: :class:`StreamPrefs` as a dict.
- ``stream_memory``: ``{"<type>:<meta id>": {"addon": url, "group": str, "label": str}}`` for the
  last stream that actually started playing for each movie or series (capped).
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields

from .stream_badges import Badges

MODES = ("Manual", "Automatic")
RESOLUTIONS = {"Best available": 0, "4K": 2160, "1440p": 1440, "1080p": 1080, "720p": 720}
CODECS = ("Any", "H.264", "HEVC", "AV1")
HDR_FORMATS = ("Any", "SDR", "HDR10", "HDR10+", "Dolby Vision")
AUDIO_FORMATS = ("Any", "Stereo", "5.1", "7.1", "Atmos")
SIZE_LIMITS = (0, 1, 2, 4, 8, 15, 25, 40, 60)  # GB; 0 = no limit
WAITS = (3, 5, 8, 10, 15)  # seconds to wait for addons before picking automatically
ATTEMPTS = (1, 2, 3, 5)  # streams tried automatically before giving up
MEMORY_LIMIT = 300
SETTING = "smart_playback"
MEMORY_SETTING = "stream_memory"


def _words(value: object) -> tuple[str, ...]:
    if isinstance(value, str):
        value = value.split(",")
    if not isinstance(value, (list, tuple)):
        return ()
    return tuple(dict.fromkeys(str(item).strip() for item in value
                               if isinstance(item, str) and str(item).strip()))[:30]


def _choice(value: object, options: Sequence, default: object) -> object:
    return value if value in options else default


@dataclass(frozen=True)
class StreamPrefs:
    mode: str = "Manual"
    resolution: str = "Best available"
    codec: str = "Any"
    hdr: str = "Any"
    audio: str = "Any"
    min_gb: int = 0
    max_gb: int = 0
    prefer_cached: bool = True
    addon_first: bool = False  # True: installed addon order beats quality
    remember: bool = True  # prefer the source that last worked for this title
    wait_s: int = 8
    attempts: int = 3
    preferred_groups: tuple[str, ...] = field(default=())
    excluded_groups: tuple[str, ...] = field(default=())
    preferred_keywords: tuple[str, ...] = field(default=())
    excluded_keywords: tuple[str, ...] = field(default=())

    @property
    def automatic(self) -> bool:
        return self.mode == "Automatic"

    @classmethod
    def load(cls, stored: object) -> StreamPrefs:
        data = stored if isinstance(stored, dict) else {}
        default = cls()
        return cls(
            str(_choice(data.get("mode"), MODES, default.mode)),
            str(_choice(data.get("resolution"), tuple(RESOLUTIONS), default.resolution)),
            str(_choice(data.get("codec"), CODECS, default.codec)),
            str(_choice(data.get("hdr"), HDR_FORMATS, default.hdr)),
            str(_choice(data.get("audio"), AUDIO_FORMATS, default.audio)),
            int(_choice(data.get("min_gb"), SIZE_LIMITS, 0)),
            int(_choice(data.get("max_gb"), SIZE_LIMITS, 0)),
            data.get("prefer_cached", True) is not False,
            data.get("addon_first") is True,
            data.get("remember", True) is not False,
            int(_choice(data.get("wait_s"), WAITS, default.wait_s)),
            int(_choice(data.get("attempts"), ATTEMPTS, default.attempts)),
            _words(data.get("preferred_groups")), _words(data.get("excluded_groups")),
            _words(data.get("preferred_keywords")), _words(data.get("excluded_keywords")),
        )

    def dump(self) -> dict[str, object]:
        data = asdict(self)
        for item in fields(self):
            if isinstance(data[item.name], tuple):
                data[item.name] = list(data[item.name])
        return data

    def cycled(self, name: str) -> StreamPrefs:
        """The next value of a multiple-choice preference (wraps around)."""
        options: Sequence = {
            "mode": MODES, "resolution": tuple(RESOLUTIONS), "codec": CODECS,
            "hdr": HDR_FORMATS, "audio": AUDIO_FORMATS, "min_gb": SIZE_LIMITS,
            "max_gb": SIZE_LIMITS, "wait_s": WAITS, "attempts": ATTEMPTS,
        }[name]
        current = getattr(self, name)
        index = options.index(current) if current in options else -1
        return StreamPrefs.load({**self.dump(), name: options[(index + 1) % len(options)]})


@dataclass(frozen=True)
class Candidate:
    """One stream as the selector sees it. ``key`` identifies it in the picker."""

    key: tuple[int, int]  # (addon position, index in the addon's answer)
    addon_url: str
    text: str
    badges: Badges
    playable: bool = True


def memory_key(type_: str, meta_id: str) -> str:
    return f"{type_}:{meta_id}"


def size_label(gb: int) -> str:
    return "No limit" if not gb else f"{gb} GB"


def _contains(text: str, words: Iterable[str]) -> bool:
    lowered = text.lower()
    return any(word.lower() in lowered for word in words)


def excluded(candidate: Candidate, prefs: StreamPrefs) -> str:
    """Why the stream is ruled out, or "". Unknown values never rule a stream out."""
    if not candidate.playable:
        return "not playable"
    badges = candidate.badges
    gb = badges.size_bytes / 1024 ** 3 if badges.size_bytes else None
    if gb is not None and prefs.min_gb and gb < prefs.min_gb:
        return "smaller than the minimum size"
    if gb is not None and prefs.max_gb and gb > prefs.max_gb:
        return "larger than the maximum size"
    if badges.group and badges.group.lower() in {group.lower() for group in prefs.excluded_groups}:
        return "excluded release group"
    if _contains(candidate.text, prefs.excluded_keywords):
        return "excluded keyword"
    return ""


def _resolution(height: int, wanted: int) -> tuple[int, int]:
    if not wanted:
        return (0, -height) if height else (1, 0)
    if not height:
        return (3, 0)
    if height == wanted:
        return (0, 0)
    if height < wanted:
        return (1, wanted - height)  # the best below the target beats anything above it
    return (2, height - wanted)


def _codec(codec: str, wanted: str) -> int:
    if wanted == "Any":
        return 0
    return 0 if codec == wanted else (1 if not codec else 2)


def _hdr(hdr: str, wanted: str) -> int:
    if wanted == "Any":
        return 0
    if wanted == "SDR":
        return 1 if not hdr else 2  # no HDR tag only suggests SDR, so it counts as unknown
    if hdr == wanted:
        return 0
    return 1 if hdr else 2


def _audio(audio: tuple[str, ...], wanted: str) -> int:
    if wanted == "Any":
        return 0
    if wanted == "Stereo":
        return 1 if not audio else 2
    return 0 if wanted in audio else (1 if not audio else 2)


def score(candidate: Candidate, prefs: StreamPrefs, memory: dict[str, str] | None = None
          ) -> tuple[int, ...]:
    """Lower is better."""
    badges = candidate.badges
    remembered = 2
    if prefs.remember and memory:
        same_addon = memory.get("addon") == candidate.addon_url
        same_group = bool(badges.group) and badges.group.lower() == memory.get("group", "").lower()
        remembered = 0 if same_addon and same_group else 1 if same_group or same_addon else 2
    position, index = candidate.key
    quality = (
        _resolution(badges.height, RESOLUTIONS.get(prefs.resolution, 0)),
        _hdr(badges.hdr, prefs.hdr),
        _codec(badges.codec, prefs.codec),
        _audio(badges.audio, prefs.audio),
        0 if badges.cached or not prefs.prefer_cached else 1,
    )
    flat = tuple(value for part in quality for value in (part if isinstance(part, tuple)
                                                         else (part,)))
    keyword = 0 if prefs.preferred_keywords and _contains(candidate.text,
                                                          prefs.preferred_keywords) else 1
    group = 0 if badges.group and badges.group.lower() in {
        item.lower() for item in prefs.preferred_groups} else 1
    order = (position, index)
    if prefs.addon_first:
        return (remembered, position, keyword, group, *flat, index)
    return (remembered, keyword, group, *flat, *order)


def rank(candidates: Iterable[Candidate], prefs: StreamPrefs,
         memory: dict[str, str] | None = None) -> list[Candidate]:
    """Playable, not excluded, best first."""
    allowed = [candidate for candidate in candidates if not excluded(candidate, prefs)]
    return sorted(allowed, key=lambda candidate: score(candidate, prefs, memory))


def pick(candidates: Iterable[Candidate], prefs: StreamPrefs, memory: dict[str, str] | None,
         tried: set[tuple[int, int]]) -> Candidate | None:
    """The best stream not tried yet in this session (so a failing list can't loop)."""
    return next((candidate for candidate in rank(candidates, prefs, memory)
                 if candidate.key not in tried), None)


def remember(stored: object, type_: str, meta_id: str, candidate: Candidate,
             label: str) -> dict[str, dict[str, str]]:
    """Updated memory with this title's working source moved to the end (newest)."""
    memory = {key: value for key, value in (stored.items() if isinstance(stored, dict) else ())
              if isinstance(key, str) and isinstance(value, dict)}
    key = memory_key(type_, meta_id)
    memory.pop(key, None)
    memory[key] = {"addon": candidate.addon_url, "group": candidate.badges.group,
                   "label": label[:120]}
    while len(memory) > MEMORY_LIMIT:
        memory.pop(next(iter(memory)))
    return memory


def recall(stored: object, type_: str, meta_id: str) -> dict[str, str] | None:
    if not isinstance(stored, dict):
        return None
    value = stored.get(memory_key(type_, meta_id))
    if not isinstance(value, dict):
        return None
    return {key: str(item) for key, item in value.items() if isinstance(item, str)}
