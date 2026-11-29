"""Color roles and generated stylesheet for the TV interface."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    background: str
    card: str
    accent: str
    focus_ring: str
    focus_bg: str
    text_primary: str
    text_secondary: str


THEMES = {
    "Cobalt": Palette("#0B0E14", "#161D2A", "#79AEFF", "#BEDAFF", "#243D61", "#FFFFFF", "#B4BDC9"),
    "Emerald": Palette("#090F0D", "#14251F", "#63D9A5", "#A5F1CC", "#1C4434", "#FFFFFF", "#B1C5BB"),
    "Sunset": Palette("#140D11", "#291923", "#FF9C82", "#FFCBBB", "#542D38", "#FFFFFF", "#CEB9C2"),
    "Mono": Palette("#101010", "#232323", "#D0D0D0", "#F1F1F1", "#3A3A3A", "#FFFFFF", "#BFBFBF"),
}
DEFAULT_THEME = "Cobalt"
# Preserve the values stored for newly created profiles by earlier releases.
LEGACY_PROFILE_COLORS = ("#2864b7", "#9554a9", "#277b61", "#b15338", "#826516", "#426d7e")


def accent_hex(value: object) -> str:
    if isinstance(value, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", value.strip()):
        return "#" + value.strip().lstrip("#").upper()
    return ""


@dataclass(frozen=True)
class Appearance:
    theme: str = DEFAULT_THEME
    accent: str = ""
    reduce_motion: bool = False

    @classmethod
    def load(cls, stored: object) -> Appearance:
        if not isinstance(stored, dict):
            return cls()
        theme = stored.get("theme")
        return cls(theme if isinstance(theme, str) and theme in THEMES else DEFAULT_THEME,
                   accent_hex(stored.get("accent")), stored.get("reduce_motion") is True)


def themed_css(appearance: Appearance) -> str:
    palette = THEMES[appearance.theme]
    accent = appearance.accent or palette.accent
    motion = "" if appearance.reduce_motion else """
        button { transition: transform 110ms ease-out; }
        button:focus { transform: scale(1.02); }
    """
    return f"""
        @define-color background {palette.background};
        @define-color card {palette.card};
        @define-color accent {accent};
        @define-color focus_ring {palette.focus_ring};
        @define-color focus_bg {palette.focus_bg};
        @define-color text_primary {palette.text_primary};
        @define-color text_secondary {palette.text_secondary};
        :root {{
            --accent-bg-color: @accent;
            --accent-color: @accent;
            --accent-fg-color: @background;
        }}
        window {{ background-color: @background; color: @text_primary; }}
        label, entry, button {{ font-size: 22px; }}
        button, entry {{ background-color: @card; color: @text_primary; border-radius: 12px; }}
        button {{ padding: 12px; }}
        button:focus, entry:focus-within, .playback:focus {{
            outline: 3px solid @focus_ring;
            outline-offset: -3px;
            background-color: @focus_bg;
        }}
        button.suggested-action, button:checked, switch:checked {{
            background-color: @accent;
            color: @background;
        }}
        button.suggested-action:focus, button:checked:focus {{
            background-color: @focus_bg;
            color: @text_primary;
        }}
        .profile-avatar {{ min-width: 68px; min-height: 68px; border-radius: 34px;
                           font-size: 30px; background-color: @accent; color: @background; }}
        .section-title {{ font-size: 32px; font-weight: bold; }}
        .row-title {{ font-size: 23px; font-weight: bold; }}
        .secondary {{ color: @text_secondary; }}
        .playback-osd {{ background-color: @card; padding: 16px; border-radius: 8px; }}
        .episode-art {{ background-color: @card; }}
        .skeleton {{ background-color: @card; border-radius: 8px; }}
        .side-rail {{ background-color: @card; border-radius: 12px; }}
        .side-rail button {{ background-color: transparent; min-height: 48px; padding: 0; border: 0; }}
        .side-rail button:focus {{ background-color: @focus_bg; }}
        .side-rail button.active {{ color: @accent; }}
        {motion}
    """
