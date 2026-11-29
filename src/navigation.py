"""Pure navigation policy shared by the window and tests."""
from dataclasses import dataclass
from enum import Enum, auto


class Back(Enum):
    CLOSE_OVERLAY = auto()
    STOP_PLAYER = auto()
    POP = auto()
    PROMPT = auto()
    EXIT = auto()


@dataclass
class BackPolicy:
    armed_at: float | None = None

    def reset(self) -> None:
        self.armed_at = None

    def decide(self, now: float, *, overlay: bool, playing: bool, depth: int) -> Back:
        for condition, result in (
            (overlay, Back.CLOSE_OVERLAY),
            (playing, Back.STOP_PLAYER),
            (depth > 1, Back.POP),
        ):
            if condition:
                self.reset()
                return result
        if self.armed_at is not None and 0 <= now - self.armed_at <= 2:
            self.reset()
            return Back.EXIT
        self.armed_at = now
        return Back.PROMPT


def move_focus(zone: str, index: int, direction: str, count: int,
               section: int) -> tuple[str, int]:
    """Deterministic sidebar and single-row focus; clamp at edges."""
    if zone == "sidebar":
        if direction == "right":
            return "content", 0
        return zone, max(0, min(3, index + {"up": -1, "down": 1}.get(direction, 0)))
    if direction == "left" and index == 0:
        return "sidebar", section
    return zone, max(0, min(count - 1, index + {"left": -1, "right": 1}.get(direction, 0)))
