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


def tinted_background(base: str, rgb: tuple[float, float, float], strength: float = 0.16) -> str:
    """Mix a little of the artwork's average color into the theme background.

    The result stays dark (capped luminance) so text and focus rings keep their contrast.
    """
    base = accent_hex(base) or "#000000"
    bg = [int(base[i:i + 2], 16) for i in (1, 3, 5)]
    mixed = [b * (1 - strength) + max(0.0, min(255.0, c)) * strength for b, c in zip(bg, rgb)]
    luminance = 0.2126 * mixed[0] + 0.7152 * mixed[1] + 0.0722 * mixed[2]
    limit = 20.0  # keep the page near-black; artwork and text must stay the brightest things
    if luminance > limit:
        mixed = [value * limit / luminance for value in mixed]
    return "#" + "".join(f"{round(value):02X}" for value in mixed)


@dataclass(frozen=True)
class Appearance:
    theme: str = DEFAULT_THEME
    accent: str = ""
    reduce_motion: bool = False
    dynamic_background: bool = True
    show_discover: bool = True

    @classmethod
    def load(cls, stored: object) -> Appearance:
        if not isinstance(stored, dict):
            return cls()
        theme = stored.get("theme")
        return cls(theme if isinstance(theme, str) and theme in THEMES else DEFAULT_THEME,
                   accent_hex(stored.get("accent")), stored.get("reduce_motion") is True,
                   stored.get("dynamic_background") is not False,
                   stored.get("show_discover") is not False)

    @property
    def palette(self) -> Palette:
        return THEMES[self.theme]


def themed_css(appearance: Appearance) -> str:
    palette = THEMES[appearance.theme]
    accent = appearance.accent or palette.accent
    motion = "" if appearance.reduce_motion else """
        button { transition: transform 110ms ease-out; }
        button:focus { transform: scale(1.02); }
        window { transition: background-color 200ms ease-out; }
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
        .side-rail {{ background-color: transparent; }}
        .side-rail button {{ background-color: transparent; min-height: 56px; padding: 0; border: 0;
                             color: @text_secondary; }}
        .side-rail button:focus {{ background-color: @focus_bg; }}
        .side-rail button.active {{ color: @accent; }}
        .hero {{ border-radius: 16px; background-color: @card; }}
        .hero-fade {{
            background-image:
                linear-gradient(to right, @background 0%, alpha(@background, 0.85) 38%,
                                alpha(@background, 0) 78%),
                linear-gradient(to top, alpha(@background, 0.9) 0%, alpha(@background, 0) 45%);
        }}
        .hero-title {{ font-size: 44px; font-weight: bold; }}
        .home-hero .hero-title {{ font-size: 60px; font-weight: 800; }}
        .hero-meta {{ font-size: 20px; color: @text_secondary; }}
        .hero-synopsis {{ font-size: 20px; }}
        .imdb-badge {{ background-color: #F5C518; color: #000000; font-size: 16px;
                       font-weight: bold; padding: 2px 8px; border-radius: 4px; }}
        .stage-fade {{
            background-image:
                linear-gradient(to right, @background 0%, alpha(@background, 0.75) 22%,
                                alpha(@background, 0) 55%),
                linear-gradient(to top, @background 0%, alpha(@background, 0.8) 22%,
                                alpha(@background, 0) 60%);
        }}
        navigation-view, navigation-view-page, toast-overlay {{ background: none; }}
        button.poster {{ padding: 0; background-color: transparent; border-radius: 10px; }}
        button.poster:focus {{ outline: 3px solid @focus_ring; outline-offset: 2px;
                               background-color: transparent; }}
        .wide-shade {{ background-image: linear-gradient(to top, alpha(black, 0.9) 0%,
                                                         alpha(black, 0) 65%); }}
        .card-badge {{ background-color: @accent; color: @background; font-size: 15px;
                       font-weight: bold; padding: 2px 8px; border-radius: 6px; }}
        .wide-title {{ font-size: 22px; font-weight: bold; }}
        .wide-code {{ font-size: 16px; font-weight: bold; color: @text_secondary; }}
        .wide-progress trough, .wide-progress progress {{ min-height: 4px; }}
        .wide-progress progress {{ background-color: @accent; }}
        button.pill {{ border-radius: 999px; padding: 8px 18px; }}
        .stream-card {{ padding: 14px 18px; }}
        .player-hud {{ padding: 28px 40px 32px 40px;
                       background-image: linear-gradient(to top, alpha(black, 0.85) 0%,
                                                         alpha(black, 0) 100%); }}
        .player-hud button {{ background-color: alpha(@card, 0.85); }}
        .player-hud button:focus {{ background-color: @focus_bg; }}
        .seekbar {{ padding: 10px 16px; }}
        .settings-panel {{ background-color: @card; border-radius: 16px; }}
        .subtitle-stage {{ background-color: #202020; border-radius: 12px; min-width: 760px; }}
        .seekbar progressbar trough, .seekbar progressbar progress {{ min-height: 8px; }}
        .seekbar progressbar progress {{ background-color: @accent; }}
        .badge {{ font-size: 16px; font-weight: bold; padding: 2px 10px; border-radius: 6px;
                  background-color: alpha(@accent, 0.22); color: @text_primary; }}
        {motion}
    """
