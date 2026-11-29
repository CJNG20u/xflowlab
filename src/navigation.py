"""Pure navigation policy shared by the window and tests."""
from dataclasses import dataclass
from enum import Enum, auto


class Back(Enum):
    CLOSE_OVERLAY = auto()
    STOP_PLAYER = auto()
    POP = auto()
    HOME = auto()
    TOP = auto()
    PROMPT = auto()
    EXIT = auto()


@dataclass
class BackPolicy:
    armed_at: float | None = None

    def reset(self) -> None:
        self.armed_at = None

    def decide(self, now: float, *, overlay: bool, playing: bool, depth: int,
               root: bool = False, scrolled_home: bool = False) -> Back:
        for condition, result in (
            (overlay, Back.CLOSE_OVERLAY),
            (playing, Back.STOP_PLAYER),
            (root and depth > 1, Back.HOME),
            (depth > 1, Back.POP),
            (scrolled_home, Back.TOP),
        ):
            if condition:
                self.reset()
                return result
        if self.armed_at is not None and 0 <= now - self.armed_at <= 2:
            self.reset()
            return Back.EXIT
        self.armed_at = now
        return Back.PROMPT

def next_index(index: int, direction: str, count: int) -> int:
    offset = {"up": -1, "down": 1, "left": -1, "right": 1}[direction]
    return max(0, min(count - 1, index + offset))
