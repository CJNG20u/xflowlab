"""Settings: a floating rounded panel with categories on the left and the category's settings on
the right, like Nuvio on Android TV.

Remote: Up/Down move through categories (the right pane follows), Right or OK enters the pane at
the row last used there, Up/Down move through its rows, Left (or Back) returns to the category.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from gi.repository import Gtk, Pango

from .. import layout

# (name, icon, subtitle); groups are separated by a thin line. Only working features appear.
CATEGORIES: tuple[tuple[tuple[str, str, str], ...], ...] = (
    (("Profiles", "system-users-symbolic", "Who's watching, and each profile's own data"),),
    (("Content & Discovery", "find-location-symbolic", "Addons, catalogs and Home rows"),
     ("Appearance", "applications-graphics-symbolic",
      "Theme, focus outline, OLED black and motion")),
    (("Playback", "media-playback-start-symbolic", "Player, languages and subtitles"),
     ("Tracking", "view-refresh-symbolic", "Trakt history, progress and watchlist")),
    (("Advanced", "applications-utilities-symbolic", "Backup, storage and diagnostics"),
     ("About", "help-about-symbolic", "Version, build and source")),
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
    icon: str = ""


@dataclass(frozen=True)
class SettingGroup:
    """Rows inside one rounded container, with an optional heading."""

    title: str
    rows: Sequence[SettingRow]


def scroll_indicators(scroll: Gtk.ScrolledWindow) -> tuple[Gtk.Image, Gtk.Image]:
    """Up/down chevrons that show when there is more to scroll. They fade instead of hiding so
    the layout never shifts."""
    size = layout.current
    up = Gtk.Image.new_from_icon_name("go-up-symbolic")
    down = Gtk.Image.new_from_icon_name("go-down-symbolic")
    for arrow in (up, down):
        arrow.set_pixel_size(size.px(24))
        arrow.add_css_class("scroll-indicator")
        arrow.set_opacity(0)
        arrow.set_can_target(False)
    adjustment = scroll.get_vadjustment()

    def update(*_args: object) -> None:
        value, lower = adjustment.get_value(), adjustment.get_lower()
        bottom = adjustment.get_upper() - adjustment.get_page_size()
        up.set_opacity(1 if value > lower + 1 else 0)
        down.set_opacity(1 if value < bottom - 1 else 0)

    adjustment.connect("value-changed", update)
    adjustment.connect("changed", update)
    return up, down


class SettingsHub(Gtk.Box):
    def __init__(self, select: Callable[[str], None]) -> None:
        size = layout.current
        super().__init__(spacing=size.px(32), vexpand=True, hexpand=True)
        self.add_css_class("panel-shell")
        self.add_css_class("settings-hub")
        self.select = select
        # Left column: categories, independently scrollable, with up/down hints.
        # hexpand=False explicitly: the labels' expand flag must not make the column share the
        # extra width with the pane (Nuvio's column is about a quarter of the panel).
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(6),
                         hexpand=False)
        column.set_size_request(size.px(440), -1)
        menu = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(18),
                       margin_top=size.px(4), margin_bottom=size.px(4))
        menu.add_css_class("settings-menu")
        menu_scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                         vscrollbar_policy=Gtk.PolicyType.EXTERNAL, vexpand=True)
        menu_scroll.set_child(Gtk.Viewport(child=menu, scroll_to_focus=True))
        up, down = scroll_indicators(menu_scroll)
        column.append(up)
        column.append(menu_scroll)
        column.append(down)
        self.append(column)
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
                body = Gtk.Box(spacing=size.px(18))
                image = Gtk.Image.new_from_icon_name(icon)
                image.set_pixel_size(size.px(28))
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
        # Right column: the selected category's page.
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=150, hexpand=True, vexpand=True)
        self.append(self.stack)
        self.rows: dict[str, list[Gtk.Button]] = {}
        self.memory: dict[str, Gtk.Button] = {}
        self.signatures: dict[str, tuple] = {}
        self.actions: dict[Gtk.Button, Callable[[Gtk.Button], None]] = {}
        self.current = next(iter(self.category_buttons))

    @property
    def categories(self) -> list[Gtk.Button]:
        return list(self.category_buttons.values())

    def category_of(self, button: Gtk.Widget | None) -> str | None:
        return next((name for name, item in self.category_buttons.items() if item is button),
                    None)

    def pane_of(self, widget: Gtk.Widget | None) -> str | None:
        return next((name for name, rows in self.rows.items() if widget in rows), None)

    def remember(self, widget: Gtk.Widget | None) -> None:
        pane = self.pane_of(widget)
        if pane is not None:
            self.memory[pane] = widget

    def entry_row(self, name: str) -> Gtk.Button | None:
        """Where Right/OK lands in a pane: the row used last time, else the first row."""
        rows = self.rows.get(name, [])
        remembered = self.memory.get(name)
        return remembered if remembered in rows else (rows[0] if rows else None)

    def show(self, name: str) -> None:
        self.current = name
        if self.stack.get_child_by_name(name) is not None:
            self.stack.set_visible_child_name(name)
        for category, button in self.category_buttons.items():
            if category == name:
                button.add_css_class("selected")
            else:
                button.remove_css_class("selected")

    def reset_panes(self) -> None:
        for name in self.category_buttons:
            if page := self.stack.get_child_by_name(name):
                self.stack.remove(page)
        self.rows.clear()
        self.memory.clear()
        self.signatures.clear()
        self.actions.clear()
        self.show(next(iter(self.category_buttons)))

    def show_loading(self) -> None:
        for name in self.category_buttons:
            self.set_rows(name, [], "Loading settings…")

    def set_rows(self, name: str, rows: list[SettingRow], note: str = "") -> None:
        self.set_groups(name, [SettingGroup("", rows)], note)

    def set_groups(self, name: str, groups: Sequence[SettingGroup], note: str = "") -> None:
        """(Re)build one category's page; focus and the remembered row keep their index.

        A page showing exactly the same thing is left alone, so focus and the screen stay put
        when values are refreshed in the background.
        """
        signature = (note, tuple((group.title, tuple(
            (row.title, row.description, row.value, row.switch, row.chevron, row.icon,
             row.action is None) for row in group.rows)) for group in groups))
        if self.signatures.get(name) == signature and name in self.rows:
            actions = (row.action for group in groups for row in group.rows if row.action)
            self.actions.update(zip(self.rows[name], actions))
            return
        self.signatures[name] = signature
        size = layout.current
        old = self.rows.get(name, [])
        for button in old:
            self.actions.pop(button, None)
        root = self.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        focused = old.index(focus) if focus in old else None
        remembered = old.index(self.memory[name]) if self.memory.get(name) in old else None
        pane = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(6))
        heading = Gtk.Label(label=name, xalign=0)
        heading.add_css_class("pane-title")
        pane.append(heading)
        subtitle = Gtk.Label(label=self.subtitles.get(name, ""), xalign=0, wrap=True,
                             wrap_mode=Pango.WrapMode.WORD_CHAR)
        subtitle.add_css_class("pane-subtitle")
        pane.append(subtitle)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(22),
                          margin_top=size.px(18), margin_bottom=size.px(6))
        if note:
            content.append(Gtk.Label(label=note, xalign=0, wrap=True, css_classes=["pane-note"],
                                     wrap_mode=Pango.WrapMode.WORD_CHAR))
        buttons: list[Gtk.Button] = []
        for group in groups:
            if not group.rows:
                continue
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(18))
            box.add_css_class("settings-group")
            if group.title:
                box.append(Gtk.Label(label=group.title, xalign=0, css_classes=["group-title"]))
            for row in group.rows:
                widget = self.row_widget(row)
                box.append(widget)
                if isinstance(widget, Gtk.Button):
                    buttons.append(widget)
            content.append(box)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    vscrollbar_policy=Gtk.PolicyType.EXTERNAL, vexpand=True)
        scroll.set_child(Gtk.Viewport(child=content, scroll_to_focus=True))
        pane.append(scroll)
        _up, down = scroll_indicators(scroll)
        pane.append(down)
        previous = self.stack.get_child_by_name(name)
        if previous is not None:
            self.stack.remove(previous)
        self.stack.add_named(pane, name)
        self.rows[name] = buttons
        if remembered is not None and buttons:
            self.memory[name] = buttons[min(remembered, len(buttons) - 1)]
        else:
            self.memory.pop(name, None)
        if self.current == name:
            self.stack.set_visible_child_name(name)
        if focused is not None and buttons:
            buttons[min(focused, len(buttons) - 1)].grab_focus()

    def row_widget(self, row: SettingRow) -> Gtk.Widget:
        size = layout.current
        body = Gtk.Box(spacing=size.px(22))
        if row.icon:
            icon = Gtk.Image.new_from_icon_name(row.icon)
            icon.set_pixel_size(size.px(30))
            icon.add_css_class("row-icon")
            icon.set_valign(Gtk.Align.CENTER)
            body.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(4), hexpand=True,
                       valign=Gtk.Align.CENTER)
        text.append(Gtk.Label(label=row.title, xalign=0, css_classes=["row-name"],
                              ellipsize=Pango.EllipsizeMode.END))
        if row.description:
            description = Gtk.Label(label=row.description, xalign=0,
                                    css_classes=["row-description"])
            if " " in row.description.strip():
                # Wrap at words, or inside a word if one is too long, so no text can widen the
                # panel past the screen.
                description.set_wrap(True)
                description.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            else:
                # Links and file paths: one line, shortened in the middle.
                description.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            text.append(description)
        body.append(text)
        if row.value:
            body.append(Gtk.Label(label=row.value, valign=Gtk.Align.CENTER,
                                  ellipsize=Pango.EllipsizeMode.MIDDLE, max_width_chars=30,
                                  css_classes=["row-value"]))
        if row.switch is not None:
            # A drawn switch: the whole row is the control, so the switch itself never takes focus.
            # hexpand=False stops the knob's expand flag from stretching the track.
            track = Gtk.Box(valign=Gtk.Align.CENTER, hexpand=False, halign=Gtk.Align.END,
                            css_classes=["toggle"])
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
        self.actions[button] = row.action
        button.connect("clicked", self.activate_row)
        return button

    def activate_row(self, button: Gtk.Button) -> None:
        if action := self.actions.get(button):
            action(button)
