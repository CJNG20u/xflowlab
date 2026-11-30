"""Player preferences, per-series memory and network recovery (pure logic).

Stored per profile:
- ``playback``: :class:`PlaybackPrefs` as a dict.
- ``series_playback``: ``{"<meta id>": {"speed": 1.0, "audio_delay_ms": 0, "sub_delay_ms": 0}}``
  for series (speed and sync offsets carry over to the next episode), capped.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

SETTING = "playback"
SERIES_SETTING = "series_playback"
SEEK_STEPS = (5, 10, 15, 30)
RESUME_MODES = ("Resume", "Start over")
WATCHED_PERCENT = (80, 85, 90, 95)
COUNTDOWNS = (5, 10, 15, 20, 30)
STILL_WATCHING = (0, 2, 3, 4, 5)  # episodes in a row before asking; 0 = never ask
RETRIES = (0, 1, 2, 3, 5)
SPEEDS = (0.5, 0.75, 1.0, 1.25, 1.5, 1.75, 2.0)
DELAY_STEP_MS = 100
DELAY_LIMIT_MS = 10_000
SERIES_LIMIT = 200


def _choice(value: object, options: tuple, default: object) -> object:
    return value if value in options and not isinstance(value, bool) else default


@dataclass(frozen=True)
class PlaybackPrefs:
    seek_s: int = 10
    resume: str = "Resume"
    watched_percent: int = 90
    countdown_s: int = 10
    still_watching: int = 3
    retries: int = 3
    keep_awake: bool = True

    @classmethod
    def load(cls, stored: object) -> PlaybackPrefs:
        data = stored if isinstance(stored, dict) else {}
        default = cls()
        return cls(
            int(_choice(data.get("seek_s"), SEEK_STEPS, default.seek_s)),
            str(_choice(data.get("resume"), RESUME_MODES, default.resume)),
            int(_choice(data.get("watched_percent"), WATCHED_PERCENT, default.watched_percent)),
            int(_choice(data.get("countdown_s"), COUNTDOWNS, default.countdown_s)),
            int(_choice(data.get("still_watching"), STILL_WATCHING, default.still_watching)),
            int(_choice(data.get("retries"), RETRIES, default.retries)),
            data.get("keep_awake", True) is not False,
        )

    def dump(self) -> dict[str, object]:
        return asdict(self)

    def cycled(self, name: str) -> PlaybackPrefs:
        options = {"seek_s": SEEK_STEPS, "resume": RESUME_MODES,
                   "watched_percent": WATCHED_PERCENT, "countdown_s": COUNTDOWNS,
                   "still_watching": STILL_WATCHING, "retries": RETRIES}[name]
        current = getattr(self, name)
        index = options.index(current) if current in options else -1
        return replace(self, **{name: options[(index + 1) % len(options)]})

    @property
    def watched_fraction(self) -> float:
        return self.watched_percent / 100


@dataclass(frozen=True)
class SeriesPrefs:
    speed: float = 1.0
    audio_delay_ms: int = 0
    sub_delay_ms: int = 0

    @classmethod
    def load(cls, stored: object) -> SeriesPrefs:
        data = stored if isinstance(stored, dict) else {}

        def delay(value: object) -> int:
            if isinstance(value, int) and not isinstance(value, bool):
                return max(-DELAY_LIMIT_MS, min(DELAY_LIMIT_MS, value))
            return 0

        speed = data.get("speed")
        return cls(float(speed) if speed in SPEEDS and not isinstance(speed, bool) else 1.0,
                   delay(data.get("audio_delay_ms")), delay(data.get("sub_delay_ms")))

    def next_speed(self) -> SeriesPrefs:
        index = SPEEDS.index(self.speed) if self.speed in SPEEDS else SPEEDS.index(1.0)
        return replace(self, speed=SPEEDS[(index + 1) % len(SPEEDS)])

    def shifted(self, name: str, steps: int) -> SeriesPrefs:
        value = getattr(self, name) + steps * DELAY_STEP_MS
        return replace(self, **{name: max(-DELAY_LIMIT_MS, min(DELAY_LIMIT_MS, value))})


def speed_label(speed: float) -> str:
    return "Normal" if speed == 1.0 else f"{speed:g}×"


def delay_label(ms: int) -> str:
    return "0 ms" if not ms else f"{ms:+d} ms"


def remember_series(stored: object, meta_id: str, prefs: SeriesPrefs) -> dict[str, dict]:
    memory = {key: value for key, value in (stored.items() if isinstance(stored, dict) else ())
              if isinstance(key, str) and isinstance(value, dict)}
    memory.pop(meta_id, None)
    if prefs != SeriesPrefs():
        memory[meta_id] = asdict(prefs)
    while len(memory) > SERIES_LIMIT:
        memory.pop(next(iter(memory)))
    return memory


def recall_series(stored: object, meta_id: str) -> SeriesPrefs:
    return SeriesPrefs.load(stored.get(meta_id) if isinstance(stored, dict) else None)


class Recovery:
    """Reconnect after a network drop mid-playback, a limited number of times.

    A failure before the stream ever started is not a drop (that's a bad stream: the picker
    or Smart Playback handles it). A run of more than ``stable_s`` seconds of playback since the
    last reconnect gives the full budget back, so one flaky evening doesn't use it all.
    """

    def __init__(self, limit: int, stable_s: float = 120.0) -> None:
        self.limit = limit
        self.stable_s = stable_s
        self.used = 0
        self.sample: tuple[float, float] | None = None
        self.stable = 0.0

    def played(self, now: float, position: float | None) -> None:
        if not self.used:
            return
        previous = self.sample
        self.sample = (now, position) if position is not None else None
        if previous is not None and position is not None:
            elapsed = now - previous[0]
            advanced = position - previous[1]
            if 0 < elapsed <= 15 and 0 < advanced <= elapsed * 4 + 1:
                self.stable += elapsed
                if self.stable >= self.stable_s:
                    self.used = 0
                return
        self.stable = 0.0

    def should_retry(self, started: bool, now: float) -> bool:
        if not started or self.used >= self.limit:
            return False
        self.used += 1
        self.played(now, None)
        return True


def premature_end(position: float, duration: float, *, network: bool) -> bool:
    """A truncated network response can look like EOF to a demuxer."""
    return network and duration > 0 and duration - position > max(12.0, duration * .03)


def still_watching_due(chain: int, prefs: PlaybackPrefs) -> bool:
    """Ask before auto-playing once ``chain`` episodes have played in a row untouched."""
    return bool(prefs.still_watching) and chain >= prefs.still_watching
