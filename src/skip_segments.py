"""Skip segments (intro, recap, opening, ending, credits) from timestamp providers.

Providers (only documented, key-free read APIs):

- **IntroDB** (introdb.app): ``GET https://api.introdb.app/segments?imdb_id=tt…&season=S&episode=E``
  (movies: ``&is_movie=true``). Response keys ``intro``, ``recap``, ``outro``, ``post_credits``;
  each ``null`` or ``{"start_sec", "end_sec", ...}``. Data is community-submitted (ODbL).
- **AniSkip** (aniskip.com): ``GET https://api.aniskip.com/v1/skip-times/{MAL id}/{episode}
  ?types=op&types=ed`` → ``{"found": bool, "results": [{"interval": {"start_time",
  "end_time"}, "skip_type": "op"|"ed"}]}``. Only for titles whose id is a MyAnimeList id
  (``mal:123`` / ``mal:123:5``); no id mapping is guessed.
- **Chapters** in the file (fallback, existing behaviour).

Nothing is invented: a provider without data returns no segments. Segments that don't fit the
media's actual duration are dropped, since they are for a different cut of the episode.
Results (including "nothing found") are cached on disk so each episode is asked once a week.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

import requests

from .playback_logic import CREDITS, INTRO

log = logging.getLogger(__name__)

INTRODB_URL = "https://api.introdb.app/segments"
ANISKIP_URL = "https://api.aniskip.com/v1/skip-times/{mal}/{episode}"
TIMEOUT = 8
CACHE_TTL = 7 * 24 * 3600
SETTING = "skip_segments"
SERIES_SETTING = "series_skip"
LABELS = {"intro": "Skip intro", "recap": "Skip recap", "opening": "Skip opening",
          "ending": "Skip ending", "credits": "Skip credits"}
MODES = ("Button", "Automatic", "Off")


@dataclass(frozen=True)
class Segment:
    kind: str  # intro | recap | opening | ending | credits
    start: float
    end: float
    source: str  # IntroDB | AniSkip | Chapters

    @property
    def label(self) -> str:
        return LABELS.get(self.kind, "Skip")


@dataclass(frozen=True)
class SkipPrefs:
    mode: str = "Button"  # Button shows "Skip intro"; Automatic skips; Off hides it
    online: bool = True  # ask IntroDB/AniSkip (off = chapters only)
    credits: bool = True  # also offer to skip end credits / endings

    @classmethod
    def load(cls, stored: object) -> SkipPrefs:
        data = stored if isinstance(stored, dict) else {}
        mode = data.get("mode")
        return cls(mode if mode in MODES else "Button", data.get("online", True) is not False,
                   data.get("credits", True) is not False)

    def dump(self) -> dict[str, object]:
        return asdict(self)

    def for_series(self, override: object) -> SkipPrefs:
        """A per-series mode (set from the player) beats the profile default."""
        return replace(self, mode=override) if override in MODES else self


@dataclass(frozen=True)
class MediaId:
    type: str
    meta_id: str
    video_id: str

    def imdb(self) -> tuple[str, int | None, int | None] | None:
        """(tt id, season, episode) for IMDb-based ids, else None."""
        parts = (self.video_id or self.meta_id).split(":")
        if not re.fullmatch(r"tt\d+", parts[0]):
            return None
        if self.type == "movie":
            return parts[0], None, None
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            return parts[0], int(parts[1]), int(parts[2])
        return None

    def mal(self) -> tuple[int, int] | None:
        """(MAL id, episode) for ``mal:ID:EP`` (or ``mal:ID`` movies = episode 1)."""
        parts = (self.video_id or self.meta_id).split(":")
        if len(parts) >= 2 and parts[0] == "mal" and parts[1].isdigit():
            episode = int(parts[-1]) if len(parts) >= 3 and parts[-1].isdigit() else 1
            return int(parts[1]), episode
        return None


def _seconds(value: Any) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
        return float(value)
    return None


def parse_introdb(data: Any) -> list[Segment]:
    segments = []
    if not isinstance(data, dict):
        return segments
    for key, kind in (("intro", "intro"), ("recap", "recap"), ("outro", "credits")):
        item = data.get(key)
        if not isinstance(item, dict):
            continue
        start, end = _seconds(item.get("start_sec")), _seconds(item.get("end_sec"))
        if start is not None and end is not None and end > start:
            segments.append(Segment(kind, start, end, "IntroDB"))
    return segments


def parse_aniskip(data: Any) -> list[Segment]:
    segments = []
    if not isinstance(data, dict) or data.get("found") is not True:
        return segments
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        interval = item.get("interval") or {}
        kind = {"op": "opening", "ed": "ending"}.get(item.get("skip_type"))
        start, end = _seconds(interval.get("start_time")), _seconds(interval.get("end_time"))
        if kind and start is not None and end is not None and end > start:
            segments.append(Segment(kind, start, end, "AniSkip"))
    return segments


def chapter_segments(chapters: list[tuple[float, str]], duration: float | None) -> list[Segment]:
    ordered = sorted(chapters)
    segments = []
    for index, (start, name) in enumerate(ordered):
        end = ordered[index + 1][0] if index + 1 < len(ordered) else (duration or 0)
        if end <= start:
            continue
        if INTRO.match(name):
            kind = "recap" if re.match(r"\s*(?:recap|previously)", name, re.IGNORECASE) else (
                "opening" if re.match(r"\s*(?:opening|op)\b", name, re.IGNORECASE) else "intro")
            segments.append(Segment(kind, start, end, "Chapters"))
        elif CREDITS.match(name):
            # Last chapter: stop just short of the end so the "ended" logic still runs.
            stop = end if index + 1 < len(ordered) else max(start, end - 1)
            kind = "ending" if re.match(r"\s*(?:ending|ed)\b", name, re.IGNORECASE) else "credits"
            segments.append(Segment(kind, start, stop, "Chapters"))
    return segments


def fits(segments: list[Segment], duration: float | None) -> list[Segment]:
    """Drop segments that can't belong to a file of this length (other cut or bad data)."""
    if not duration or duration <= 0:
        return segments
    return [segment for segment in segments if segment.end <= duration + 5]


def active(segments: list[Segment], position: float | None, prefs: SkipPrefs
           ) -> Segment | None:
    """The segment the playhead is in, if it should be offered."""
    if position is None or prefs.mode == "Off":
        return None
    for segment in segments:
        if segment.kind in ("credits", "ending") and not prefs.credits:
            continue
        if segment.start <= position < segment.end - 0.5:
            return segment
    return None


class SkipProvider:
    """Online lookups with a small JSON disk cache. Thread-safe enough for one worker."""

    def __init__(self, cache_dir: Path, session: requests.Session | None = None,
                 clock: Any = time.time) -> None:
        self.cache_file = cache_dir / "skip-segments.json"
        self.session = session or requests.Session()
        self.clock = clock
        self.cache: dict[str, Any] | None = None

    def _load(self) -> dict[str, Any]:
        if self.cache is None:
            try:
                self.cache = json.loads(self.cache_file.read_text())
                if not isinstance(self.cache, dict):
                    self.cache = {}
            except (OSError, ValueError):
                self.cache = {}
        return self.cache

    def _save(self) -> None:
        cache = self._load()
        now = self.clock()
        for key in [key for key, value in cache.items()
                    if not isinstance(value, dict) or now - value.get("at", 0) > CACHE_TTL]:
            del cache[key]
        try:
            self.cache_file.parent.mkdir(parents=True, exist_ok=True)
            self.cache_file.write_text(json.dumps(cache))
        except OSError:
            log.warning("Could not write the skip-segment cache")

    def _get(self, url: str, params: Any) -> Any:
        response = self.session.get(url, params=params, timeout=TIMEOUT)
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return response.json()

    def lookup(self, media: MediaId) -> list[Segment]:
        imdb, mal = media.imdb(), media.mal()
        if imdb is None and mal is None:
            return []
        key = f"{media.type}:{media.video_id or media.meta_id}"
        cache = self._load()
        entry = cache.get(key)
        if isinstance(entry, dict) and self.clock() - entry.get("at", 0) <= CACHE_TTL:
            return [Segment(**item) for item in entry.get("segments", [])
                    if isinstance(item, dict)]
        segments: list[Segment] = []
        try:
            if imdb is not None:
                tt, season, episode = imdb
                params: dict[str, Any] = {"imdb_id": tt}
                if season is None:
                    params["is_movie"] = "true"
                else:
                    params.update(season=season, episode=episode)
                segments = parse_introdb(self._get(INTRODB_URL, params))
            elif mal is not None:
                segments = parse_aniskip(self._get(
                    ANISKIP_URL.format(mal=mal[0], episode=mal[1]),
                    [("types", "op"), ("types", "ed")]))
        except (requests.RequestException, ValueError) as error:
            # Not cached: a network failure is retried next time.
            log.info("Skip-segment lookup failed (%s)", type(error).__name__)
            return []
        cache[key] = {"at": self.clock(), "segments": [asdict(item) for item in segments]}
        self._save()
        return segments

    def close(self) -> None:
        self.session.close()
