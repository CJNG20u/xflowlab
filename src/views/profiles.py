"""Remote-friendly profile widgets."""
from collections.abc import Callable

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


def name_editor(name: str, save: Callable[[str], None], *, placeholder: str = "Profile name",
                comma: bool = False, symbols: str = "",
                max_length: int = 40, masked: bool = False, numeric: bool = False) -> tuple[Gtk.Box, Gtk.Button]:
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    entry = Gtk.Entry(text=name, placeholder_text=placeholder, max_length=max_length,
                      visibility=not masked)
    body.append(entry)
    keys, first = entry_keys(entry, ("," if comma else "") + symbols,
                             alphabet="" if numeric else "ABCDEFGHIJKLMNOPQRSTUVWXYZ",
                             space=not numeric)
    body.append(keys)
    submit = Gtk.Button(label="Save", halign=Gtk.Align.END, css_classes=["dialog-button"])
    submit.connect("clicked", lambda _: save(entry.get_text()))
    entry.connect("activate", lambda _: save(entry.get_text()))
    body.append(submit)
    return body, first


def entry_keys(entry: Gtk.Entry, symbols: str, *, uppercase: bool = True,
               space: bool = True, alphabet: str = "ABCDEFGHIJKLMNOPQRSTUVWXYZ") -> tuple[Gtk.Grid, Gtk.Button]:
    keys = Gtk.Grid(column_homogeneous=True, column_spacing=8, row_spacing=8)
    keys.add_css_class("keyboard")
    letters: list[Gtk.Button] = []
    first: Gtk.Button | None = None
    caps = uppercase
    entry.set_position(-1)

    def insert(value: str) -> None:
        position = entry.get_position()
        entry.set_position(entry.insert_text(value, position))

    def shift(_button: Gtk.Button) -> None:
        nonlocal caps
        caps = not caps
        for key in letters:
            text = key.get_label()
            key.set_label(text.upper() if caps else text.lower())

    characters = (alphabet if caps else alphabet.lower()) + "0123456789" + symbols
    for index, char in enumerate(characters):
        key = Gtk.Button(label=char)
        first = first or key
        key.connect("clicked", lambda button: insert(button.get_label()))
        keys.attach(key, index % 12, index // 12, 1, 1)
        if char.isalpha():
            letters.append(key)

    row = (len(characters) + 11) // 12
    if letters:
        shift_key = Gtk.Button(label="Shift")
        shift_key.connect("clicked", shift)
        keys.attach(shift_key, 0, row, 3, 1)
    if space:
        space_key = Gtk.Button(label="Space")
        space_key.connect("clicked", lambda _: insert(" "))
        keys.attach(space_key, 3, row, 4, 1)
    delete = Gtk.Button(label="Delete")
    delete.connect("clicked", lambda _: entry.delete_text(max(0, entry.get_position() - 1),
                                                        entry.get_position()))
    keys.attach(delete, 7, row, 5, 1)
    return keys, first or delete
