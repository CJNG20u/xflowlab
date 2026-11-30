"""Player HUD logic without GTK: chapter skips, time labels and scrub acceleration."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

INTRO = re.compile(r"^\s*(?:intro|opening|op|recap|previously(?: on)?)\b", re.IGNORECASE)
CREDITS = re.compile(r"^\s*(?:credits|end(?:ing)?(?: credits)?|ed|outro)\b", re.IGNORECASE)


def format_time(seconds: float | None) -> str:
    if seconds is None or seconds < 0 or seconds != seconds:
        return "--:--"
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def skip_target(chapters: list[tuple[float, str]], position: float | None,
                duration: float | None) -> tuple[str, float] | None:
    """("Skip intro" | "Skip credits", seek target) while inside such a chapter."""
    if position is None:
        return None
    ordered = sorted(chapters)
    for index, (start, name) in enumerate(ordered):
        end = ordered[index + 1][0] if index + 1 < len(ordered) else (duration or 0)
        if not start <= position < end:
            continue
        if INTRO.match(name):
            return "Skip intro", end
        if CREDITS.match(name):
            # Jump to the next chapter if there is one (post-credits scenes), else the end.
            return "Skip credits", end if index + 1 < len(ordered) else max(0.0, end - 1)
        return None
    return None


@dataclass
class Scrubber:
    """Holding Left/Right (key repeat) speeds seeking up: 10 s, then 30 s, then 60 s steps."""

    window: float = 0.45
    last: float = field(default=-1.0)
    direction: int = 0
    repeats: int = 0

    def step(self, now: float, direction: int, base: int = 10) -> int:
        """Seconds to seek: ``base`` (the seek-interval setting), then 3× and 6× when held."""
        if direction == self.direction and 0 <= now - self.last <= self.window:
            self.repeats += 1
        else:
            self.repeats = 0
        self.last, self.direction = now, direction
        size = base if self.repeats < 4 else 3 * base if self.repeats < 10 else 6 * base
        return direction * size
