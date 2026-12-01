"""Layout constants designed at 1920×1080 and scaled to the actual window.

GTK sizes are logical pixels, so a 4K TV at 200 % scaling is 1920 wide here and gets 1.0; a 4K TV
at 100 % gets 2.0 and a 720p panel ~0.67. Every size in the UI should come from this module.
"""
from __future__ import annotations

from dataclasses import dataclass

REFERENCE_WIDTH = 1920
MIN_SCALE, MAX_SCALE = 0.6, 2.0


def scale_for(width: int, height: int = 0) -> float:
    """Scale factor for a window size; the tighter of width and height wins (ultrawide-safe)."""
    if width <= 0:
        return 1.0
    factor = width / REFERENCE_WIDTH
    if height > 0:
        factor = min(factor, height / 1080)
    return max(MIN_SCALE, min(MAX_SCALE, factor))


@dataclass(frozen=True)
class Layout:
    """Sizes at 1080p (logical px). Use ``px()`` for the scaled value."""

    scale: float = 1.0
    rail_width: int = 100          # collapsed sidebar
    rail_expanded: int = 280
    rail_icon: int = 30
    rail_spacing: int = 26
    profile_avatar: int = 68
    content_start: int = 136       # left edge of hero text and rows (just right of the rail)
    hero_fraction: float = 0.50    # hero region = upper half of the screen
    hero_top: float = 0.13         # hero text starts this far down the screen
    logo_width: int = 430
    logo_height: int = 130
    synopsis_width: int = 700
    poster_width: int = 190
    poster_height: int = 285
    wide_width: int = 340
    wide_height: int = 191
    card_spacing: int = 16
    row_spacing: int = 34
    focus_pad: int = 14            # room around a row so a scaled/ringed card is never clipped
    radius: int = 8
    dialog_margin: int = 32
    # Full-bleed artwork, anchored top-right.
    stage_width: float = 0.86
    stage_height: float = 0.78

    def px(self, value: float) -> int:
        return max(1, round(value * self.scale))


# Updated by the window from the real surface size before pages are built.
current = Layout()
# False with Appearance → Reduce motion: scrolling jumps and nothing fades or slides.
animations = True
SCROLL_MS = 240
SLIDE_MS = 180


def set_scale(factor: float) -> Layout:
    global current
    current = Layout(scale=factor)
    return current
