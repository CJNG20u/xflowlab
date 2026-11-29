"""Remote-friendly profile widgets."""
from collections.abc import Callable

from gi.repository import Gdk, Gtk

from ..db import Profile

COLUMNS = 4


def avatar(profile: Profile, *, active: bool = False) -> Gtk.Button:
    button = Gtk.Button()
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    initial = Gtk.Label(label=profile.name[:1].upper(), halign=Gtk.Align.CENTER)
    initial.add_css_class("profile-avatar")
    color = Gdk.RGBA()
    if color.parse(profile.color):
        attrs = initial.get_style_context()
        css = Gtk.CssProvider()
        css.load_from_data(f"label {{ background-color: {color.to_string()}; }}".encode())
        attrs.add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    body.append(initial)
    label = Gtk.Label(label=profile.name, wrap=True, max_width_chars=16)
    body.append(label)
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


def name_editor(name: str, save: Callable[[str], None]) -> tuple[Gtk.Box, Gtk.Button]:
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    entry = Gtk.Entry(text=name, placeholder_text="Profile name", max_length=40)
    body.append(entry)
    keys = Gtk.Grid(column_homogeneous=True, column_spacing=4, row_spacing=4)
    body.append(keys)
    letters = []
    caps = True

    def insert(value: str) -> None:
        position = entry.get_position()
        entry.set_position(entry.insert_text(value, position))

    def shift(_button: Gtk.Button) -> None:
        nonlocal caps
        caps = not caps
        for key in letters:
            text = key.get_label()
            key.set_label(text.upper() if caps else text.lower())

    for index, char in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"):
        key = Gtk.Button(label=char)
        key.connect("clicked", lambda button: insert(button.get_label()))
        keys.attach(key, index % 9, index // 9, 1, 1)
        if char.isalpha():
            letters.append(key)

    for label, column, width, callback in (
        ("Shift", 0, 2, shift),
        ("Space", 2, 4, lambda _: insert(" ")),
        ("Delete", 6, 3, lambda _: entry.delete_text(max(0, entry.get_position() - 1),
                                                     entry.get_position())),
    ):
        key = Gtk.Button(label=label)
        key.connect("clicked", callback)
        keys.attach(key, column, 4, width, 1)
    submit = Gtk.Button(label="Save")
    submit.connect("clicked", lambda _: save(entry.get_text()))
    entry.connect("activate", lambda _: save(entry.get_text()))
    body.append(submit)
    entry.set_position(-1)
    return body, letters[0]
