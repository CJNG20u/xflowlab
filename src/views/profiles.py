"""Remote-friendly profile widgets."""
from gi.repository import Gtk

from .. import layout
from ..db import Profile
from ..profile_avatars import avatar_texture
from ..theme import avatar_class

COLUMNS = 4


def avatar(profile: Profile, *, active: bool = False,
           assets: dict[str, bytes] | None = None, label: str | None = None) -> Gtk.Button:
    button = Gtk.Button()
    size = layout.current
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(8))
    initial = Gtk.Label(label=profile.name[:1].upper())
    art = Gtk.Overlay(child=initial, halign=Gtk.Align.CENTER, overflow=Gtk.Overflow.HIDDEN)
    width = size.px(size.profile_avatar)
    art.set_size_request(width, width)
    art.add_css_class("profile-avatar")
    if color := avatar_class(profile.color):
        art.add_css_class(color)
    if image := avatar_texture(profile.avatar, assets or {}):
        picture = Gtk.Picture(paintable=image, can_shrink=True, content_fit=Gtk.ContentFit.COVER)
        art.add_overlay(picture)
        initial.set_visible(False)
    body.append(art)
    body.append(Gtk.Label(label=label or profile.name, wrap=True, max_width_chars=16))
    if active:
        body.append(Gtk.Label(label="Active"))
    button.set_child(body)
    return button


def profile_grid(buttons: list[Gtk.Button]) -> Gtk.ScrolledWindow:
    grid = Gtk.Grid(column_spacing=16, row_spacing=16, column_homogeneous=True,
                    valign=Gtk.Align.START)
    for index, button in enumerate(buttons):
        grid.attach(button, index % COLUMNS, index // COLUMNS, 1, 1)
    scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
    viewport = Gtk.Viewport(scroll_to_focus=True)
    viewport.set_child(grid)
    scroll.set_child(viewport)
    return scroll


def grid_index(index: int, direction: str, count: int) -> int:
    column = index % COLUMNS
    if direction == "left" and column:
        return index - 1
    if direction == "right" and column < COLUMNS - 1:
        return min(index + 1, count - 1)
    if direction == "up" and index >= COLUMNS:
        return index - COLUMNS
    if direction == "down" and index // COLUMNS < (count - 1) // COLUMNS:
        return min(index + COLUMNS, count - 1)
    return index
