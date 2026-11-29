"""Color roles and generated stylesheet for the TV interface."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace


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
    # Default: near-black with a muted coral focus accent.
    "Cinema": Palette("#0B0B0B", "#141414", "#E0675A", "#E0675A", "#2A1A18", "#F5F5F5", "#A0A0A0"),
    "Cobalt": Palette("#0B0E14", "#161D2A", "#79AEFF", "#BEDAFF", "#243D61", "#FFFFFF", "#B4BDC9"),
    "Emerald": Palette("#090F0D", "#14251F", "#63D9A5", "#A5F1CC", "#1C4434", "#FFFFFF", "#B1C5BB"),
    "Sunset": Palette("#140D11", "#291923", "#FF9C82", "#FFCBBB", "#542D38", "#FFFFFF", "#CEB9C2"),
    "Mono": Palette("#101010", "#232323", "#D0D0D0", "#F1F1F1", "#3A3A3A", "#FFFFFF", "#BFBFBF"),
}
DEFAULT_THEME = "Cinema"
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
    dynamic_background: bool = False  # retired: the page stays near-black behind the artwork
    show_discover: bool = False
    oled: bool = False  # pure black page and near-black surfaces for OLED TVs

    @classmethod
    def load(cls, stored: object) -> Appearance:
        if not isinstance(stored, dict):
            return cls()
        theme = stored.get("theme")
        return cls(theme if isinstance(theme, str) and theme in THEMES else DEFAULT_THEME,
                   accent_hex(stored.get("accent")), stored.get("reduce_motion") is True,
                   False, stored.get("show_discover") is True, stored.get("oled") is True)

    @property
    def palette(self) -> Palette:
        return THEMES[self.theme]


def themed_css(appearance: Appearance, scale: float = 1.0) -> str:
    """The whole stylesheet. Sizes are 1080p values scaled by ``scale`` (see src/layout.py)."""
    palette = THEMES[appearance.theme]
    if appearance.oled:
        palette = replace(palette, background="#000000", card="#0A0A0A")
    accent = appearance.accent or palette.accent
    ring = appearance.accent or palette.focus_ring

    def px(value: float) -> str:
        return f"{max(1, round(value * scale))}px"

    rise = px(16)
    keyframes = "" if appearance.reduce_motion else f"""
        @keyframes page-enter {{ from {{ opacity: 0; transform: translateY({rise}); }}
                                to {{ opacity: 1; transform: none; }} }}
        @keyframes hero-enter {{ from {{ opacity: 0.25; }} to {{ opacity: 1; }} }}
        .page-enter {{ animation: page-enter 240ms cubic-bezier(0.2, 0.8, 0.2, 1); }}
        .hero-enter {{ animation: hero-enter 260ms ease-out; }}
    """
    motion = "" if appearance.reduce_motion else keyframes + """
        button { transition: transform 180ms ease-out, outline-color 180ms ease-out,
                             background-color 160ms ease-out, color 160ms ease-out; }
        button.poster:focus { transform: scale(1.04); }
        button:focus { transform: scale(1.02); }
        .side-rail button:focus { transform: none; }
        .stage-art { transition: opacity 220ms ease-out; }
    """
    return f"""
        @define-color background {palette.background};
        @define-color card {palette.card};
        @define-color accent {accent};
        @define-color focus_ring {ring};
        @define-color focus_bg {palette.focus_bg};
        @define-color text_primary {palette.text_primary};
        @define-color text_secondary {palette.text_secondary};
        :root {{
            --accent-bg-color: @accent;
            --accent-color: @accent;
            --accent-fg-color: @background;
            --window-bg-color: @background;
            --view-bg-color: @background;
        }}
        window {{ background-color: @background; color: @text_primary; }}
        label, entry, button {{ font-size: {px(22)}; }}
        button, entry {{ background-color: @card; color: @text_primary; border-radius: {px(8)};
                         box-shadow: none; border: none; }}
        button {{ padding: {px(12)}; outline: {px(3)} solid transparent; }}
        button:focus, entry:focus-within, .playback:focus {{
            outline: {px(3)} solid @focus_ring;
            outline-offset: {px(-3)};
            background-color: @focus_bg;
        }}
        button.suggested-action, button:checked, switch:checked {{
            background-color: @text_primary;
            color: @background;
        }}
        button.suggested-action:focus, button:checked:focus {{
            background-color: @focus_bg;
            color: @text_primary;
        }}
        scrollbar {{ opacity: 0; min-width: 0; min-height: 0; }}
        navigation-view, navigation-view-page, toast-overlay, scrolledwindow, viewport {{
            background: none;
        }}
        navigation-view-page {{ padding: {px(48)} {px(64)} {px(36)} 0; }}
        navigation-view-page.home-page, navigation-view-page.playback-page {{ padding: 0; }}
        .profile-avatar {{ min-width: {px(68)}; min-height: {px(68)}; border-radius: {px(34)};
                           font-size: {px(30)}; background-color: @accent; color: @background; }}
        .section-title {{ font-size: {px(34)}; font-weight: bold; }}
        .row-title {{ font-size: {px(26)}; font-weight: bold; }}
        .secondary {{ color: @text_secondary; }}
        .playback-osd {{ background-color: @card; padding: {px(16)}; border-radius: {px(8)}; }}
        .episode-art {{ background-color: @card; }}
        .skeleton {{ background-color: @card; border-radius: {px(8)}; }}

        /* Sidebar: monochrome icons, no panel. Selected page = bright icon + accent bar;
           focused item = ring. When expanded it fades the content behind it. */
        .side-rail {{ background-color: transparent; }}
        .side-rail.expanded {{
            background-image: linear-gradient(to right, @background 0%, alpha(@background, 0.92) 70%,
                                              alpha(@background, 0) 100%);
        }}
        .side-rail button {{ background-color: transparent; padding: {px(10)} {px(14)};
                             border-radius: {px(10)}; color: alpha(@text_primary, 0.55); }}
        .side-rail button label {{ font-size: {px(24)}; font-weight: bold; }}
        .side-rail button.active {{ color: @text_primary; }}
        .side-rail button:focus {{ outline: {px(3)} solid @focus_ring; outline-offset: 0;
                                   background-color: alpha(@text_primary, 0.08);
                                   color: @text_primary; }}

        /* Home hero (text) and the full-bleed stage artwork behind it. */
        .hero {{ border-radius: {px(16)}; background-color: @card; }}
        .hero-fade {{
            background-image:
                linear-gradient(to right, @background 0%, alpha(@background, 0.85) 38%,
                                alpha(@background, 0) 78%),
                linear-gradient(to top, alpha(@background, 0.9) 0%, alpha(@background, 0) 45%);
        }}
        .hero-title {{ font-size: {px(44)}; font-weight: bold; }}
        .home-hero .hero-title {{ font-size: {px(56)}; font-weight: 800; }}
        .hero-meta {{ font-size: {px(21)}; color: alpha(@text_primary, 0.85); }}
        .hero-synopsis {{ font-size: {px(21)}; color: alpha(@text_primary, 0.85); }}
        .imdb-badge {{ background-color: #F5C518; color: #000000; font-size: {px(16)};
                       font-weight: 900; padding: {px(1)} {px(7)}; border-radius: {px(4)}; }}
        .imdb-score {{ font-size: {px(21)}; font-weight: bold; }}
        .stage-fade {{
            background-image:
                linear-gradient(to right, @background 0%, alpha(@background, 0.88) 18%,
                                alpha(@background, 0.35) 42%, alpha(@background, 0) 62%),
                linear-gradient(to top, @background 0%, alpha(@background, 0.92) 18%,
                                alpha(@background, 0.4) 40%, alpha(@background, 0) 62%);
        }}

        /* Cards: rounded artwork, thin accent ring when focused, scale via transform only
           (layout never changes, so neighbours don't move). */
        button.poster {{ padding: 0; background-color: transparent; border-radius: {px(8)};
                         outline: {px(3)} solid transparent; outline-offset: {px(3)}; }}
        button.poster:focus {{ outline: {px(3)} solid @focus_ring; outline-offset: {px(3)};
                               background-color: transparent; }}
        .card-art {{ border-radius: {px(8)}; background-color: @card; }}
        .card-title {{ font-size: {px(20)}; color: alpha(@text_primary, 0.85); }}
        button.poster:focus .card-title {{ color: @text_primary; }}
        .card-subtitle {{ font-size: {px(16)}; color: @text_secondary; }}
        .card-progress trough {{ min-height: {px(4)}; background-color: alpha(white, 0.25);
                                 border-radius: {px(2)}; }}
        .card-progress progress {{ min-height: {px(4)}; background-color: @accent;
                                   border-radius: {px(2)}; }}
        .see-all-card {{ background-color: alpha(@text_primary, 0.08); }}
        .see-all-card label {{ font-size: {px(22)}; font-weight: bold; }}

        button.pill {{ border-radius: {px(8)}; padding: {px(8)} {px(18)}; }}

        /* Settings: grouped categories on the left, rows in a card on the right. */
        .settings-hub {{ padding-top: {px(12)}; }}
        button.category-item {{ border-radius: {px(26)}; padding: {px(16)} {px(22)};
                                background-color: alpha(@card, 0.9);
                                color: alpha(@text_primary, 0.8); }}
        button.category-item label {{ font-size: {px(22)}; }}
        button.category-item.selected {{ background-color: alpha(@text_primary, 0.10);
                                         color: @text_primary; }}
        button.category-item:focus {{ background-color: alpha(@text_primary, 0.12);
                                      color: @text_primary; outline-offset: 0; }}
        .chevron {{ font-size: {px(26)}; color: @text_secondary; }}
        .settings-separator {{ background-color: alpha(@text_primary, 0.08);
                               margin: {px(4)} {px(20)}; min-height: 1px; }}
        .pane-title {{ font-size: {px(40)}; }}
        .pane-subtitle {{ font-size: {px(20)}; color: @text_secondary; }}
        .pane-note {{ font-size: {px(18)}; color: @text_secondary; }}
        .settings-card {{ background-color: alpha(@card, 0.9); border-radius: {px(24)};
                          padding: {px(20)}; }}
        button.setting-row, .setting-row.static {{
            background-color: @background; border-radius: {px(26)};
            padding: {px(18)} {px(26)};
        }}
        button.setting-row:focus {{ background-color: alpha(@text_primary, 0.06);
                                    outline-offset: 0; }}
        .row-name {{ font-size: {px(22)}; }}
        .row-description {{ font-size: {px(16)}; color: @text_secondary; }}
        .row-value {{ font-size: {px(20)}; color: @text_secondary; }}
        .toggle {{ min-width: {px(58)}; min-height: {px(32)}; border-radius: {px(16)};
                   padding: {px(4)}; background-color: alpha(@text_primary, 0.22); }}
        .toggle.on {{ background-color: @accent; }}
        .toggle .knob {{ min-width: {px(24)}; min-height: {px(24)}; border-radius: {px(12)};
                         background-color: #FFFFFF; }}

        /* Addons page: compact outlined buttons, one panel with hairline-separated rows. */
        button.small-button {{ font-size: {px(18)}; font-weight: bold; padding: {px(7)} {px(16)};
                               background-color: transparent; border-radius: {px(8)};
                               box-shadow: inset 0 0 0 1px alpha(@text_primary, 0.22); }}
        button.small-button:focus {{ background-color: alpha(@text_primary, 0.08);
                                     box-shadow: none; }}
        button.small-button:disabled {{ color: alpha(@text_primary, 0.25);
                                        box-shadow: inset 0 0 0 1px alpha(@text_primary, 0.06); }}
        button.primary-button {{ background-color: @text_primary; color: @background;
                                 box-shadow: none; }}
        button.primary-button:focus {{ background-color: @text_primary; color: @background; }}
        button.destructive-text {{ color: #F0605A; }}
        .addon-list {{ background-color: alpha(@card, 0.9); border-radius: {px(14)};
                       box-shadow: inset 0 0 0 1px alpha(@text_primary, 0.07); }}
        .addon-row {{ padding: {px(18)} {px(24)};
                      border-bottom: 1px solid alpha(@text_primary, 0.07); }}
        .addon-row:last-child {{ border-bottom: none; }}
        .addon-dot {{ font-size: {px(14)}; margin-top: {px(4)}; }}
        .addon-dot.on {{ color: #3DD68C; }}
        .addon-dot.off {{ color: alpha(@text_primary, 0.3); }}
        .addon-name {{ font-size: {px(22)}; font-weight: bold; }}
        .addon-url {{ font-size: {px(17)}; color: @text_secondary; }}
        .stream-card {{ padding: {px(14)} {px(18)}; }}
        .player-hud {{ padding: {px(28)} {px(40)} {px(32)} {px(40)};
                       background-image: linear-gradient(to top, alpha(black, 0.85) 0%,
                                                         alpha(black, 0) 100%); }}
        .player-hud button {{ background-color: alpha(@card, 0.85); }}
        .player-hud button:focus {{ background-color: @focus_bg; }}
        .seekbar {{ padding: {px(10)} {px(16)}; }}
        .settings-panel {{ background-color: @card; border-radius: {px(16)}; }}
        .subtitle-stage {{ background-color: #202020; border-radius: {px(12)};
                           min-width: {px(760)}; }}
        .seekbar progressbar trough, .seekbar progressbar progress {{ min-height: {px(8)}; }}
        .seekbar progressbar progress {{ background-color: @accent; }}
        .badge {{ font-size: {px(16)}; font-weight: bold; padding: {px(2)} {px(10)};
                  border-radius: {px(6)}; background-color: alpha(@accent, 0.22);
                  color: @text_primary; }}
        {motion}
    """
