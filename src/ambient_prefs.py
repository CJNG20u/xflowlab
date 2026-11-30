"""Ambient mode / OLED protection settings and timing (pure logic)."""
from __future__ import annotations

from dataclasses import asdict, dataclass

SETTING = "ambient"
MODES = ("Off", "Artwork", "Black")
TIMEOUTS = (2, 5, 10, 15, 30)  # minutes without a button press
SLIDE_S = 20  # seconds per artwork
CLOCK_MOVE_S = 60  # the clock moves this often on the black screen (burn-in)


@dataclass(frozen=True)
class AmbientPrefs:
    mode: str = "Off"
    timeout_min: int = 10
    clock: bool = True
    dim: bool = True  # artwork at reduced brightness

    @classmethod
    def load(cls, stored: object) -> AmbientPrefs:
        data = stored if isinstance(stored, dict) else {}
        mode, timeout = data.get("mode"), data.get("timeout_min")
        return cls(mode if mode in MODES else "Off",
                   timeout if timeout in TIMEOUTS and not isinstance(timeout, bool) else 10,
                   data.get("clock", True) is not False, data.get("dim", True) is not False)

    def dump(self) -> dict[str, object]:
        return asdict(self)


def due(prefs: AmbientPrefs, idle_s: float, playing: bool) -> bool:
    """Start ambient mode? Never while a video plays."""
    return prefs.mode != "Off" and not playing and idle_s >= prefs.timeout_min * 60


def clock_position(minute: int, width: int, height: int, box: tuple[int, int]) -> tuple[int, int]:
    """Where the clock sits on the black screen: a slow walk across a 4×3 grid so no pixel
    stays lit in one place."""
    cells = [(column, row) for row in range(3) for column in range(4)]
    column, row = cells[(minute * 5) % len(cells)]
    free_x, free_y = max(0, width - box[0]), max(0, height - box[1])
    return round(free_x * column / 3), round(free_y * row / 2)
