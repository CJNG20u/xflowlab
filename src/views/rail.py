"""Focus-driven navigation rail for top-level destinations."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

DESTINATIONS = {
    "Home": "go-home-symbolic",
    "Discover": "find-location-symbolic",
    "Search": "system-search-symbolic",
    "Library": "user-bookmarks-symbolic",
    "Addons": "application-x-addon-symbolic",
    "Settings": "emblem-system-symbolic",
}


class SideRail(Gtk.Box):
    def __init__(self, select: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("side-rail")
        self.buttons: dict[str, Gtk.Button] = {}
        self.labels: list[Gtk.Label] = []
        for name, icon in DESTINATIONS.items():
            button = Gtk.Button()
            button.update_property([Gtk.AccessibleProperty.LABEL], [name])
            button.set_tooltip_text(name)
            body = Gtk.Box(spacing=14)
            image = Gtk.Image.new_from_icon_name(icon)
            image.set_pixel_size(28)
            image.set_size_request(72, -1)
            body.append(image)
            label = Gtk.Label(label=name, xalign=0)
            body.append(label)
            button.set_child(body)
            button.connect("clicked", lambda _button, section=name: select(section))
            self.buttons[name] = button
            self.labels.append(label)
            self.append(button)
        self.expanded: bool | None = None
        self.set_expanded(False)

    def set_expanded(self, expanded: bool) -> None:
        if self.expanded == expanded:
            return
        self.expanded = expanded
        self.set_size_request(260 if expanded else 72, -1)
        for label in self.labels:
            label.set_visible(expanded)

    def set_active(self, section: str) -> None:
        for name, button in self.buttons.items():
            if name == section:
                button.add_css_class("active")
            else:
                button.remove_css_class("active")
