"""Two-pane Settings: grouped categories on the left, the category's settings on the right.

Remote: Up/Down move through categories (the right pane follows), Right or OK enters the pane,
Up/Down move through its rows, Left (or Back) returns to the category list.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Gtk, Pango

from .. import layout

# (name, icon, subtitle); groups are separated by a thin line.
CATEGORIES: tuple[tuple[tuple[str, str, str], ...], ...] = (
    (("Profiles", "system-users-symbolic", "Who's watching, and each profile's own data"),
     ("Appearance", "applications-graphics-symbolic", "Theme, accent, OLED black and motion"),
     ("Home", "go-home-symbolic", "Rows on the Home screen")),
    (("Playback", "media-playback-start-symbolic", "Languages, autoplay and decoding"),
     ("Subtitles", "media-view-subtitles-symbolic", "Size, colors, position and preview")),
    (("Addons", "application-x-addon-symbolic", "Stremio addons for catalogs and streams"),
     ("Integrations", "network-workgroup-symbolic", "Trakt history, progress and watchlist")),
    (("Backup", "drive-harddisk-symbolic", "Save or restore every profile"),
     ("Advanced", "applications-utilities-symbolic", "Storage and troubleshooting"),
     ("About", "help-about-symbolic", "Version, build and logs")),
)


@dataclass(frozen=True)
class SettingRow:
    """One row in a pane. ``switch`` shows an on/off toggle; ``value`` a text value."""

    title: str
    description: str = ""
    value: str = ""
    switch: bool | None = None
    action: Callable[[Gtk.Button], None] | None = None
    chevron: bool = False


class SettingsHub(Gtk.Box):
    def __init__(self, select: Callable[[str], None]) -> None:
        size = layout.current
        super().__init__(spacing=size.px(32), vexpand=True)
        self.add_css_class("settings-hub")
        self.select = select
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(10))
        menu.set_size_request(size.px(400), -1)
        menu.add_css_class("settings-menu")
        menu_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         vscrollbar_policy=Gtk.PolicyType.EXTERNAL)
        menu_scroll.set_child(Gtk.Viewport(child=menu, scroll_to_focus=True))
        self.append(menu_scroll)
        self.category_buttons: dict[str, Gtk.Button] = {}
        self.subtitles: dict[str, str] = {}
        for index, group in enumerate(CATEGORIES):
            if index:
                separator = Gtk.Separator()
                separator.add_css_class("settings-separator")
                menu.append(separator)
            for name, icon, subtitle in group:
                button = Gtk.Button()
                button.add_css_class("category-item")
                body = Gtk.Box(spacing=size.px(16))
                image = Gtk.Image.new_from_icon_name(icon)
                image.set_pixel_size(size.px(24))
                body.append(image)
                text = Gtk.Label(label=name, xalign=0, hexpand=True,
                                 ellipsize=Pango.EllipsizeMode.END)
                body.append(text)
                body.append(Gtk.Label(label="›", css_classes=["chevron"]))
                button.set_child(body)
                button.update_property([Gtk.AccessibleProperty.LABEL], [name])
                button.connect("clicked", lambda _, name=name: self.select(name))
                menu.append(button)
                self.category_buttons[name] = button
                self.subtitles[name] = subtitle
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=150, hexpand=True, vexpand=True)
        self.append(self.stack)
        self.rows: dict[str, list[Gtk.Button]] = {}
        self.signatures: dict[str, tuple] = {}
        self.current = next(iter(self.category_buttons))

    @property
    def categories(self) -> list[Gtk.Button]:
        return list(self.category_buttons.values())

    def category_of(self, button: Gtk.Widget | None) -> str | None:
        return next((name for name, item in self.category_buttons.items() if item is button),
                    None)

    def pane_of(self, widget: Gtk.Widget | None) -> str | None:
        return next((name for name, rows in self.rows.items() if widget in rows), None)

    def show(self, name: str) -> None:
        self.current = name
        if self.stack.get_child_by_name(name) is not None:
            self.stack.set_visible_child_name(name)
        for category, button in self.category_buttons.items():
            if category == name:
                button.add_css_class("selected")
            else:
                button.remove_css_class("selected")

    def set_rows(self, name: str, rows: list[SettingRow], note: str = "") -> None:
        """(Re)build one category's pane; keeps focus on the same row index if it had it.

        A pane whose rows show exactly the same thing is left alone, so focus, the remembered
        row and the screen stay put when values are refreshed in the background.
        """
        signature = (note, tuple((row.title, row.description, row.value, row.switch,
                                  row.chevron, row.action is None) for row in rows))
        if self.signatures.get(name) == signature and name in self.rows:
            return
        self.signatures[name] = signature
        size = layout.current
        old = self.rows.get(name, [])
        root = self.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        focused = old.index(focus) if focus in old else None
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(10))
        heading = Gtk.Label(label=name, xalign=0)
        heading.add_css_class("pane-title")
        pane.append(heading)
        subtitle = Gtk.Label(label=self.subtitles.get(name, ""), xalign=0)
        subtitle.add_css_class("pane-subtitle")
        pane.append(subtitle)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(12),
                       margin_top=size.px(14))
        card.add_css_class("settings-card")
        if note:
            card.append(Gtk.Label(label=note, xalign=0, wrap=True, css_classes=["pane-note"]))
        buttons: list[Gtk.Button] = []
        for row in rows:
            widget = self.row_widget(row)
            card.append(widget)
            if isinstance(widget, Gtk.Button):
                buttons.append(widget)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.EXTERNAL, vexpand=True)
        scroll.set_child(Gtk.Viewport(child=card, scroll_to_focus=True))
        pane.append(scroll)
        previous = self.stack.get_child_by_name(name)
        if previous is not None:
            self.stack.remove(previous)
        self.stack.add_named(pane, name)
        self.rows[name] = buttons
        if self.current == name:
            self.stack.set_visible_child_name(name)
        if focused is not None and buttons:
            buttons[min(focused, len(buttons) - 1)].grab_focus()

    @staticmethod
    def row_widget(row: SettingRow) -> Gtk.Widget:
        size = layout.current
        body = Gtk.Box(spacing=size.px(18))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(4), hexpand=True,
                       valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=row.title, xalign=0, css_classes=["row-name"]))
        if row.description:
            text.append(Gtk.Label(label=row.description, xalign=0, wrap=True,
                                  css_classes=["row-description"]))
        body.append(text)
        if row.value:
            body.append(Gtk.Label(label=row.value, valign=Gtk.Align.CENTER,
                                  ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=34,
                                  css_classes=["row-value"]))
        if row.switch is not None:
            # A drawn switch: the whole row is the control, so the switch itself never takes focus.
            track = Gtk.Box(valign=Gtk.Align.CENTER, css_classes=["toggle"])
            if row.switch:
                track.add_css_class("on")
            knob = Gtk.Box(css_classes=["knob"],
                           halign=Gtk.Align.END if row.switch else Gtk.Align.START,
                           hexpand=True)
            track.append(knob)
            body.append(track)
        if row.chevron:
            body.append(Gtk.Label(label="›", valign=Gtk.Align.CENTER, css_classes=["chevron"]))
        if row.action is None:
            info = Gtk.Box(css_classes=["setting-row", "static"])
            info.append(body)
            return info
        button = Gtk.Button(child=body, css_classes=["setting-row"])
        state = "" if row.switch is None else (" On" if row.switch else " Off")
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               [f"{row.title}{state} {row.value}".strip()])
        button.connect("clicked", row.action)
        return button
