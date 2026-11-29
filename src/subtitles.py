"""Subtitle style settings, their mpv options and the Settings preview CSS (no GTK)."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, fields, replace

SETTING = "subtitle_style"
COLORS = {"White": "#FFFFFF", "Yellow": "#FFE14D", "Cyan": "#6EE7F2", "Green": "#7CE38B",
          "Black": "#000000", "Gray": "#8A8F98"}
POSITIONS = (0, 5, 10, 20, 30, 40, 50)
OPACITIES = (0, 25, 50, 75, 100)


def _hex(value: object, default: str) -> str:
    if isinstance(value, str) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
        return value.upper()
    return default


def _choice(value: object, options: tuple[int, ...], default: int) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value in options \
        else default


@dataclass(frozen=True)
class SubtitleStyle:
    position: int = 0          # % raised from the bottom edge
    bold: bool = False
    color: str = "#FFFFFF"
    back_color: str = "#000000"
    back_opacity: int = 0      # 0 = no box, outline only
    outline_color: str = "#000000"
    styled_ass: bool = True    # keep the fonts/colors that styled (ASS/SSA) subtitles bring

    @classmethod
    def load(cls, stored: object) -> SubtitleStyle:
        if not isinstance(stored, dict):
            return cls()
        default = cls()
        return cls(
            _choice(stored.get("position"), POSITIONS, default.position),
            stored.get("bold") is True,
            _hex(stored.get("color"), default.color),
            _hex(stored.get("back_color"), default.back_color),
            _choice(stored.get("back_opacity"), OPACITIES, default.back_opacity),
            _hex(stored.get("outline_color"), default.outline_color),
            stored.get("styled_ass") is not False,
        )

    def dump(self) -> dict[str, object]:
        return asdict(self)

    def cycled(self, field: str) -> SubtitleStyle:
        """The next value of one setting, as a D-pad OK press steps through it."""
        if field not in {item.name for item in fields(self)}:
            raise KeyError(field)
        value = getattr(self, field)
        if isinstance(value, bool):
            return replace(self, **{field: not value})
        if field == "position":
            return replace(self, position=_next(POSITIONS, value))
        if field == "back_opacity":
            return replace(self, back_opacity=_next(OPACITIES, value))
        palette = list(COLORS.values())
        return replace(self, **{field: _next(tuple(palette), value)})

    def mpv_options(self) -> dict[str, str]:
        alpha = round(self.back_opacity * 255 / 100)
        return {
            "sub-pos": str(100 - self.position),
            "sub-bold": "yes" if self.bold else "no",
            "sub-color": self.color,
            # mpv colors with alpha are #AARRGGBB.
            "sub-back-color": f"#{alpha:02X}{self.back_color[1:]}",
            "sub-border-style": "background-box" if self.back_opacity else "outline-and-shadow",
            "sub-outline-color": self.outline_color,
            "sub-ass-override": "no" if self.styled_ass else "force",
        }

    def preview_css(self, scale: float = 1.0) -> str:
        back = self.back_color
        rgb = ", ".join(str(int(back[i:i + 2], 16)) for i in (1, 3, 5))
        outline = self.outline_color
        shadow = ", ".join(f"{x}px {y}px 0 {outline}" for x, y in
                           ((-2, 0), (2, 0), (0, -2), (0, 2)))
        return (
            ".subtitle-preview {"
            f" color: {self.color}; font-size: {round(30 * scale)}px;"
            f" font-weight: {'bold' if self.bold else 'normal'};"
            f" background-color: rgba({rgb}, {self.back_opacity / 100:.2f});"
            f" text-shadow: {shadow if not self.back_opacity else 'none'};"
            " padding: 6px 14px; border-radius: 4px; }"
            f" .subtitle-stage {{ padding-bottom: {12 + self.position * 3}px; }}"
        )


def color_name(value: str) -> str:
    return next((name for name, hex_ in COLORS.items() if hex_ == value), value)


def _next(options: tuple, value: object) -> object:
    try:
        return options[(options.index(value) + 1) % len(options)]
    except ValueError:
        return options[0]
