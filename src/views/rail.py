"""Minimal icon sidebar for the root pages, drawn over the content.

Collapsed it is a narrow strip of monochrome icons, vertically centred. When it holds focus it
widens and shows labels on top of a fade, without moving the content underneath.
"""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

from .. import layout
from .common import animate

# Root pages: the rail shows on these, Back from any of them (except Home) returns Home.
ROOT_PAGES = ("Home", "Discover", "Search", "Library", "Addons", "Music", "Settings")
# Rail entries in display order. Discover is optional (Appearance), Addons lives in Settings.
RAIL_ITEMS = {
    "Home": "go-home-symbolic",
    "Search": "system-search-symbolic",
    "Library": "user-bookmarks-symbolic",
    "Discover": "view-grid-symbolic",
    "Music": "folder-music-symbolic",
    "Settings": "emblem-system-symbolic",
}
# Kept for callers that iterate the root pages.
DESTINATIONS = ROOT_PAGES


class SideRail(Gtk.Box):
    def __init__(self, select: Callable[[str], None]) -> None:
        size = layout.current
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(size.rail_spacing),
                         valign=Gtk.Align.FILL, halign=Gtk.Align.START)
        self.add_css_class("side-rail")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                             spacing=size.px(size.rail_spacing), valign=Gtk.Align.CENTER,
                             vexpand=True, margin_start=size.px(20))
        self.append(self.group)
        self.buttons: dict[str, Gtk.Button] = {}
        self.labels: list[Gtk.Label] = []
        for name, icon in RAIL_ITEMS.items():
            button = Gtk.Button(halign=Gtk.Align.START)
            button.update_property([Gtk.AccessibleProperty.LABEL], [name])
            body = Gtk.Box(spacing=size.px(18))
            image = Gtk.Image.new_from_icon_name(icon)
            image.set_pixel_size(size.px(size.rail_icon))
            body.append(image)
            label = Gtk.Label(label=name, xalign=0)
            body.append(label)
            button.set_child(body)
            button.connect("clicked", lambda _button, section=name: select(section))
            self.buttons[name] = button
            self.labels.append(label)
            self.group.append(button)
        self.buttons["Discover"].set_visible(False)
        self.buttons["Music"].set_visible(False)
        self.expanded: bool | None = None
        self.set_expanded(False)

    def visible_buttons(self) -> list[Gtk.Button]:
        return [button for button in self.buttons.values() if button.get_visible()]

    def set_expanded(self, expanded: bool) -> None:
        if self.expanded == expanded:
            return
        self.expanded = expanded
        size = layout.current
        target = size.px(size.rail_expanded if expanded else size.rail_width)
        start = self.get_size_request()[0]
        if start <= 0:
            start = target
        # Labels appear at once when opening (clipped while the strip slides out) and go away
        # at once when closing, so text never wraps mid-animation.
        for label in self.labels:
            label.set_visible(expanded)
        animate(self, start, target, lambda width: self.set_size_request(round(width), -1),
                duration=layout.SLIDE_MS)
        if expanded:
            self.add_css_class("expanded")
        else:
            self.remove_css_class("expanded")

    def set_active(self, section: str) -> None:
        for name, button in self.buttons.items():
            if name == section:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")
