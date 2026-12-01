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
    # Surfaces of the floating panels (Settings, dialogs): outer panel, group, control (row),
    # selected control, hairlines and an "on" switch track.
    panel: str = "#1D2226"
    group: str = "#232D30"
    control: str = "#050505"
    selected: str = "#263136"
    divider: str = "#343B40"
    switch_on: str = "#24636B"


THEMES = {
    # Default: Nuvio's black and charcoal, teal switches, green→purple focus outline.
    "Nuvio": Palette("#000000", "#1D2226", "#38D9DC", "#5487FF", "#263136", "#F2F2F2", "#A0A5A8"),
    "Cinema": Palette("#0B0B0B", "#141414", "#E0675A", "#E0675A", "#2A1A18", "#F5F5F5", "#A0A0A0",
                      "#191919", "#222222", "#050505", "#2C2C2C", "#353535", "#8E3F37"),
    "Cobalt": Palette("#0B0E14", "#161D2A", "#79AEFF", "#BEDAFF", "#243D61", "#FFFFFF", "#B4BDC9",
                      "#161D2A", "#1E2838", "#06080C", "#243D61", "#2C3A50", "#2F5D9C"),
    "Emerald": Palette("#090F0D", "#14251F", "#63D9A5", "#A5F1CC", "#1C4434", "#FFFFFF", "#B1C5BB",
                       "#14251F", "#1B3129", "#050807", "#1C4434", "#29443A", "#24795A"),
    "Sunset": Palette("#140D11", "#291923", "#FF9C82", "#FFCBBB", "#542D38", "#FFFFFF", "#CEB9C2",
                      "#291923", "#33202C", "#0A0608", "#542D38", "#4A3341", "#A0503F"),
    "Mono": Palette("#101010", "#232323", "#D0D0D0", "#F1F1F1", "#3A3A3A", "#FFFFFF", "#BFBFBF",
                    "#1E1E1E", "#272727", "#060606", "#3A3A3A", "#3C3C3C", "#6A6A6A"),
}
DEFAULT_THEME = "Nuvio"
# Nuvio's focus outline: green on the left through cyan and blue to purple on the right.
FOCUS_GRADIENT = ("#56E52C", "#38D9DC", "#5487FF", "#913CFF")
# Preserve the values stored for newly created profiles by earlier releases.
LEGACY_PROFILE_COLORS = ("#2864b7", "#9554a9", "#277b61", "#b15338", "#826516", "#426d7e")
# Profile avatar colours (the first six are the ones earlier releases already stored).
AVATAR_COLORS = (("Blue", "#2864b7"), ("Purple", "#9554a9"), ("Green", "#277b61"),
                 ("Rust", "#b15338"), ("Gold", "#826516"), ("Teal", "#426d7e"),
                 ("Pink", "#b8336a"), ("Slate", "#4a5568"))


def avatar_class(color: str) -> str:
    """CSS class for a stored profile colour; "" (the theme accent) for unknown values."""
    lowered = color.lower()
    return next((f"avatar-{index}" for index, (_, value) in enumerate(AVATAR_COLORS)
                 if value == lowered), "")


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
    focus_gradient: bool = True  # green→purple focus outline; off = solid accent ring
    show_music: bool = False
    music_ambient: bool = False

    @classmethod
    def load(cls, stored: object) -> Appearance:
        if not isinstance(stored, dict):
            return cls()
        theme = stored.get("theme")
        return cls(theme if isinstance(theme, str) and theme in THEMES else DEFAULT_THEME,
                   accent_hex(stored.get("accent")), stored.get("reduce_motion") is True,
                   False, stored.get("show_discover") is True, stored.get("oled") is True,
                   stored.get("focus_gradient") is not False, stored.get("show_music") is True,
                   stored.get("music_ambient") is True)

    @property
    def palette(self) -> Palette:
        return THEMES[self.theme]


def focus_image(appearance: Appearance, opacity: float = 1.0) -> str:
    """The image painted in a focused control's border: the gradient or a solid ring."""
    if appearance.focus_gradient:
        stops = ", ".join(f"alpha({color}, {opacity})" if opacity < 1 else color
                          for color in FOCUS_GRADIENT)
        return f"linear-gradient(to right, {stops})"
    ring = "@focus_ring" if opacity >= 1 else f"alpha(@focus_ring, {opacity})"
    return f"linear-gradient({ring}, {ring})"


def themed_css(appearance: Appearance, scale: float = 1.0) -> str:
    avatar_css = " ".join(f".profile-avatar.avatar-{index} {{ background-color: {value}; "
                          f"color: #ffffff; }}" for index, (_, value) in enumerate(AVATAR_COLORS))
    """The whole stylesheet. Sizes are 1080p values scaled by ``scale`` (see src/layout.py).

    Focus outline: every control keeps a transparent border of the same width at all times (so
    nothing moves). Focus paints two background layers: the control's fill clipped to the
    padding box, and the gradient clipped to the border box, so the ring follows the rounded
    shape exactly.
    """
    palette = THEMES[appearance.theme]
    if appearance.oled:
        palette = replace(palette, background="#000000", card="#0A0A0A", panel="#0D0F10",
                          group="#141819", control="#000000")
    accent = appearance.accent or palette.accent
    ring = appearance.accent or palette.focus_ring

    def px(value: float) -> str:
        return f"{max(1, round(value * scale))}px"

    border = px(3)
    image = focus_image(appearance)
    dim = focus_image(appearance, 0.6)

    def focused(fill: str, outline: str = image) -> str:
        return (f"background-image: linear-gradient({fill}, {fill}), {outline}; "
                "background-clip: padding-box, border-box; "
                "background-origin: border-box, border-box; border-color: transparent;")

    rise = px(16)
    keyframes = "" if appearance.reduce_motion else f"""
        @keyframes page-enter {{ from {{ opacity: 0; transform: translateY({rise}); }}
                                to {{ opacity: 1; transform: none; }} }}
        @keyframes hero-enter {{ from {{ opacity: 0.25; }} to {{ opacity: 1; }} }}
        @keyframes dialog-enter {{ from {{ opacity: 0; transform: scale(0.96); }}
                                  to {{ opacity: 1; transform: none; }} }}
        .page-enter {{ animation: page-enter 240ms cubic-bezier(0.2, 0.8, 0.2, 1); }}
        .hero-enter {{ animation: hero-enter 260ms ease-out; }}
        popover.tv-dialog > contents, .tv-text-dialog {{ animation: dialog-enter 160ms ease-out; }}
    """
    motion = "" if appearance.reduce_motion else keyframes + """
        button, entry, .card-art { transition: transform 160ms ease-out,
                                               background-color 150ms ease-out,
                                               background-image 150ms ease-out,
                                               color 150ms ease-out; }
        button.poster:focus { transform: scale(1.04); }
        button:focus { transform: scale(1.02); }
        .side-rail button:focus, button.setting-row:focus, button.category-item:focus,
        button.list-row:focus, .keyboard button:focus { transform: none; }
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
        @define-color panel {palette.panel};
        @define-color group {palette.group};
        @define-color control {palette.control};
        @define-color selected {palette.selected};
        @define-color divider {palette.divider};
        @define-color switch_on {appearance.accent or palette.switch_on};
        :root {{
            --accent-bg-color: @accent;
            --accent-color: @accent;
            --accent-fg-color: @background;
            --window-bg-color: @background;
            --view-bg-color: @background;
        }}
        window {{ background-color: @background; color: @text_primary; }}
        label, entry, button {{ font-size: {px(22)}; }}
        button, entry {{ background-color: @card; color: @text_primary; border-radius: {px(16)};
                         box-shadow: none; outline: none; border: {border} solid transparent;
                         background-clip: border-box; }}
        button {{ padding: {px(10)} {px(16)}; }}
        button:focus, .playback:focus {{ {focused("@focus_bg")} }}
        entry {{ border-radius: 999px; padding: {px(12)} {px(26)}; background-color: @control;
                 font-size: {px(24)}; min-height: {px(40)}; }}
        entry:focus-within {{ {focused("@control")} }}
        button.suggested-action, button:checked, switch:checked {{
            background-color: @text_primary;
            color: @background;
        }}
        button.suggested-action:focus, button:checked:focus {{
            {focused("@text_primary")} color: @background;
        }}
        button:disabled {{ color: alpha(@text_primary, 0.3); }}
        scrollbar {{ opacity: 0; min-width: 0; min-height: 0; }}
        navigation-view, navigation-view-page, toast-overlay, scrolledwindow, viewport {{
            background: none;
        }}
        navigation-view-page {{ padding: {px(48)} {px(64)} {px(36)} 0; }}
        .music-library {{ background: #000000; }}
        .music-bar {{
            padding: {px(8)} {px(14)};
            border-radius: {px(26)};
            background: #1d2226;
        }}
        navigation-view-page.home-page, navigation-view-page.playback-page {{ padding: 0; }}
        navigation-view-page.panel-page {{ padding: 0; background-color: #000000; }}
        .profile-avatar {{ min-width: {px(68)}; min-height: {px(68)}; border-radius: {px(34)};
                           font-size: {px(30)}; background-color: @accent; color: @background; }}
        {avatar_css}
        .section-title {{ font-size: {px(34)}; font-weight: bold; }}
        .row-title {{ font-size: {px(26)}; font-weight: bold; }}
        .secondary {{ color: @text_secondary; }}
        .playback-osd {{ background-color: alpha(@panel, 0.92); padding: {px(18)} {px(24)};
                         border-radius: {px(30)}; }}
        .episode-art {{ background-color: @card; }}
        .skeleton {{ background-color: @group; border-radius: {px(16)}; }}

        /* Sidebar: monochrome icons, no panel. Selected page = bright icon; focused = ring.
           When expanded it fades the content behind it. */
        .side-rail {{ background-color: transparent; }}
        .side-rail.expanded {{
            background-image: linear-gradient(to right, @background 0%, alpha(@background, 0.92) 70%,
                                              alpha(@background, 0) 100%);
        }}
        .side-rail button {{ background-color: transparent; padding: {px(8)} {px(12)};
                             border-radius: 999px; color: alpha(@text_primary, 0.55); }}
        .side-rail button label {{ font-size: {px(24)}; }}
        .side-rail button.active {{ color: @text_primary; }}
        .side-rail button:focus {{ {focused("@selected")} color: @text_primary; }}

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

        /* Cards: the artwork frame carries the focus ring in its own border, so the ring hugs
           the rounded poster; the card scales via transform only (neighbours never move). */
        button.poster, button.poster:focus {{ padding: 0; background: none; border: none;
                                              border-radius: {px(12)}; }}
        .card-art {{ border-radius: {px(12)}; background-color: @card;
                     border: {border} solid transparent; background-clip: padding-box; }}
        button.poster:focus .card-art {{ {focused("@card")} }}
        .card-title {{ font-size: {px(20)}; color: alpha(@text_primary, 0.85); }}
        button.poster:focus .card-title {{ color: @text_primary; }}
        .card-subtitle {{ font-size: {px(16)}; color: @text_secondary; }}
        .card-progress trough {{ min-height: {px(4)}; background-color: alpha(white, 0.25);
                                 border-radius: {px(2)}; }}
        .card-progress progress {{ min-height: {px(4)}; background-color: @accent;
                                   border-radius: {px(2)}; }}
        .see-all-card {{ background-color: @group; }}
        .see-all-card label {{ font-size: {px(22)}; }}

        button.pill {{ border-radius: 999px; padding: {px(8)} {px(22)}; }}

        /* Floating panel shared by Settings and its sub-pages: pure black page, charcoal panel
           with large rounded corners and generous margins. */
        .panel-shell {{ background-color: @panel; border-radius: {px(44)};
                        padding: {px(36)} {px(40)}; margin: {px(54)} {px(77)}; }}
        .panel-shell .section-title, .pane-title {{ font-size: {px(42)}; font-weight: normal; }}
        .pane-subtitle, .panel-note {{ font-size: {px(23)}; color: @text_secondary; }}
        .pane-note {{ font-size: {px(21)}; color: @text_secondary; margin: 0 {px(10)}; }}
        .scroll-indicator {{ color: @text_secondary; }}
        .panel-shell label, popover.tv-dialog label, .tv-text-dialog label {{ font-weight: 400; }}
        .toggle {{ min-width: {px(64)}; }}

        /* Settings categories: pills with an icon, a label and a chevron. The open category
           keeps a dimmer gradient outline while focus is in its pane. */
        button.category-item {{ border-radius: 999px; padding: 0 {px(28)};
                                min-height: {px(84)}; background-color: @control;
                                color: alpha(@text_primary, 0.85); }}
        button.category-item label {{ font-size: {px(27)}; }}
        button.category-item.selected {{ {focused("@selected", dim)} color: @text_primary; }}
        button.category-item:focus {{ {focused("@selected")} color: @text_primary; }}
        .chevron {{ font-size: {px(28)}; color: @text_secondary; }}
        .settings-separator {{ background-color: @divider; min-height: 1px;
                               margin: {px(4)} {px(30)}; }}

        /* Settings pane: groups (rounded charcoal) holding black pill rows. */
        .settings-group {{ background-color: @group; border-radius: {px(30)};
                           padding: {px(22)} {px(22)}; }}
        .group-title {{ font-size: {px(26)}; margin: 0 {px(8)} {px(4)} {px(8)}; }}
        button.setting-row, .setting-row.static, button.list-row {{
            background-color: @control; border-radius: 999px; padding: {px(16)} {px(34)};
            min-height: {px(64)};
        }}
        button.setting-row:focus, button.list-row:focus {{ {focused("@control")} }}
        button.list-row label {{ font-size: {px(27)}; }}
        .row-icon {{ color: @text_primary; }}
        .row-name {{ font-size: {px(28)}; }}
        .row-description {{ font-size: {px(21)}; color: @text_secondary; }}
        .row-value {{ font-size: {px(24)}; color: @text_secondary; }}
        .toggle {{ min-width: {px(64)}; min-height: {px(34)}; border-radius: {px(17)};
                   padding: {px(4)}; background-color: alpha(@text_primary, 0.2); }}
        .toggle.on {{ background-color: @switch_on; }}
        .toggle .knob {{ min-width: {px(26)}; min-height: {px(26)}; border-radius: {px(13)};
                         background-color: #FFFFFF; }}

        /* Dialogs: centred floating panel over a dimmed screen; pill actions. */
        .scrim {{ background-color: alpha(black, 0.62); }}
        .ambient {{ background-color: #000000; }}
        .ambient-shade {{ background-color: alpha(black, 0.45); }}
        .ambient-clock {{ font-size: {px(120)}; font-weight: 300; color: alpha(white, 0.82); }}
        popover.tv-dialog {{ background: none; box-shadow: none; }}
        popover.tv-dialog > contents {{
            background-color: @panel; color: @text_primary; border-radius: {px(40)};
            padding: {px(36)} {px(40)}; min-width: {px(560)}; border: none;
            box-shadow: 0 {px(24)} {px(80)} alpha(black, 0.7);
        }}
        .tv-text-dialog {{
            background-color: @panel; color: @text_primary; border-radius: {px(40)};
            padding: {px(24)} {px(32)}; min-width: {px(620)};
            box-shadow: 0 {px(24)} {px(80)} alpha(black, 0.7);
        }}
        .dialog-title {{ font-size: {px(36)}; }}
        .dialog-message {{ font-size: {px(23)}; color: @text_secondary; }}
        button.dialog-button, button.menu-item {{ border-radius: 999px; background-color: @control;
                                                  padding: {px(14)} {px(36)}; }}
        button.dialog-button label, button.menu-item label {{ font-size: {px(26)}; }}
        button.dialog-button:focus, button.menu-item:focus {{ {focused("@selected")} }}
        button.destructive label, button.destructive-text {{ color: #FF6B63; }}
        .keyboard button {{ border-radius: {px(14)}; background-color: @control;
                            padding: {px(8)} {px(4)}; }}
        .keyboard button label {{ font-size: {px(24)}; }}
        .keyboard button:focus {{ {focused("@selected")} }}
        toast {{ background-color: @panel; color: @text_primary; border-radius: 999px;
                 padding: {px(8)} {px(28)}; box-shadow: 0 {px(10)} {px(40)} alpha(black, 0.6); }}
        toast label {{ font-size: {px(23)}; }}

        /* Addons page: header actions, then a group of black pill rows. */
        button.small-button {{ font-size: {px(20)}; padding: {px(8)} {px(22)};
                               background-color: @group; border-radius: 999px; }}
        button.small-button label {{ font-size: {px(20)}; }}
        button.small-button:focus {{ {focused("@selected")} }}
        button.small-button:disabled {{ color: alpha(@text_primary, 0.25);
                                        background-color: alpha(@group, 0.5); }}
        button.primary-button {{ background-color: @text_primary; color: @background; }}
        button.primary-button label {{ color: @background; }}
        button.primary-button:focus {{ {focused("@text_primary")} }}
        .addon-list {{ background-color: @group; border-radius: {px(30)}; padding: {px(14)}; }}
        .addon-row {{ background-color: @control; border-radius: 999px;
                      padding: {px(14)} {px(20)} {px(14)} {px(32)}; margin: {px(7)} 0; }}
        .addon-dot {{ font-size: {px(14)}; margin-top: {px(6)}; }}
        .addon-dot.on {{ color: #3DD68C; }}
        .addon-dot.off {{ color: alpha(@text_primary, 0.3); }}
        .addon-name {{ font-size: {px(26)}; }}
        .addon-url {{ font-size: {px(19)}; color: @text_secondary; }}
        .stream-card {{ padding: {px(14)} {px(22)}; border-radius: {px(24)};
                        background-color: @group; }}
        .player-hud {{ padding: {px(28)} {px(40)} {px(32)} {px(40)};
                       background-image: linear-gradient(to top, alpha(black, 0.85) 0%,
                                                         alpha(black, 0) 100%); }}
        .player-hud button {{ background-color: alpha(@panel, 0.85); border-radius: 999px; }}
        .player-hud button:focus {{ {focused("@selected")} }}
        .seekbar {{ padding: {px(10)} {px(16)}; }}
        .settings-panel {{ background-color: @panel; border-radius: {px(30)}; }}
        .subtitle-stage {{ background-color: #202020; border-radius: {px(24)};
                           min-width: {px(760)}; }}
        .seekbar progressbar trough, .seekbar progressbar progress {{ min-height: {px(8)}; }}
        .seekbar progressbar progress {{ background-color: @accent; }}
        .badge {{ font-size: {px(16)}; font-weight: bold; padding: {px(2)} {px(10)};
                  border-radius: {px(6)}; background-color: alpha(@accent, 0.22);
                  color: @text_primary; }}
        {motion}
    """
