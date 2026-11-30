"""Shared TV components: the centred dialog and its pill buttons.

``TVDialog`` is a ``Gtk.Popover`` so the existing popover handling (Back closes it, D-pad moves
inside it, ``iter_popovers`` finds it) keeps working, but it is drawn as a floating rounded
panel in the middle of the screen over a dimmed backdrop instead of hanging off a widget.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence

from gi.repository import Gdk, Gtk, Pango

from .. import layout
from .common import ScrollBody


class TVDialog(Gtk.Popover):
    def __init__(self, body: Gtk.Widget, *, title: str = "", message: str = "") -> None:
        super().__init__(has_arrow=False, position=Gtk.PositionType.BOTTOM, autohide=True)
        self.add_css_class("tv-dialog")
        size = layout.current
        self.body = body
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(18))
        if title:
            panel.append(Gtk.Label(label=title, xalign=0, wrap=True, max_width_chars=40,
                                   wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   css_classes=["dialog-title"]))
        if message:
            panel.append(Gtk.Label(label=message, xalign=0, wrap=True, max_width_chars=48,
                                   wrap_mode=Pango.WrapMode.WORD_CHAR,
                                   css_classes=["dialog-message"]))
        panel.append(body)
        self.set_child(panel)

    def place(self) -> None:
        """Centre on the parent (a full-window host). Called before showing."""
        host = self.get_parent()
        if host is None:
            return
        width, height = host.get_width(), host.get_height()
        if width <= 0 or height <= 0:
            return
        natural = self.measure(Gtk.Orientation.VERTICAL, -1)[1]
        rect = Gdk.Rectangle()
        rect.x = width // 2
        rect.y = max(0, (height - natural) // 2 - 1)
        rect.width = 1
        rect.height = 1
        self.set_pointing_to(rect)


def dialog_button(label: str, callback: Callable[[], None], *,
                  destructive: bool = False, menu: bool = False) -> Gtk.Button:
    """Large pill action. ``menu`` = full-width left-aligned list item."""
    button = Gtk.Button(label=label)
    button.add_css_class("menu-item" if menu else "dialog-button")
    if destructive:
        button.add_css_class("destructive")
    child = button.get_child()
    if menu and isinstance(child, Gtk.Label):
        child.set_xalign(0)
    button.connect("clicked", lambda _: callback())
    return button


def action_row(buttons: Sequence[Gtk.Button]) -> Gtk.Box:
    """Dialog actions, right-aligned side by side (Left/Right move between them)."""
    size = layout.current
    row = Gtk.Box(spacing=size.px(16), halign=Gtk.Align.END, margin_top=size.px(10))
    for button in buttons:
        row.append(button)
    return row


def menu_list(buttons: Sequence[Gtk.Widget]) -> Gtk.Box:
    """A vertical list of pill items (Up/Down move between them)."""
    size = layout.current
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(12))
    for button in buttons:
        box.append(button)
    return box


def scroll_menu(buttons: Sequence[Gtk.Button]) -> ScrollBody:
    scroll = ScrollBody(menu_list(buttons))
    scroll.set_max_content_height(layout.current.px(500))
    scroll.set_propagate_natural_height(True)
    scroll.viewport.set_scroll_to_focus(True)
    return scroll


def qr_png(text: str) -> bytes | None:
    """A QR code PNG from the ``qrencode`` tool (a package dependency). Call off the main loop."""
    import subprocess

    try:
        return subprocess.run(["qrencode", "-o", "-", "-s", "7", "-m", "2", "--", text],
                              capture_output=True, check=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None


def qr_picture(png: bytes) -> Gtk.Picture:
    from gi.repository import GLib

    texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(png))
    return Gtk.Picture(paintable=texture, can_shrink=False, halign=Gtk.Align.CENTER)


def pin_pad(done: Callable[[str], None], *, length: int = 8) -> tuple[Gtk.Box, Gtk.Button]:
    """A remote-friendly PIN keypad: dots, 1–9 / Delete 0 OK. Calls ``done(pin)`` on OK."""
    size = layout.current
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(16))
    dots = Gtk.Label(label="", css_classes=["pin-dots"], halign=Gtk.Align.CENTER)
    body.append(dots)
    digits: list[str] = []
    grid = Gtk.Grid(column_spacing=size.px(10), row_spacing=size.px(10),
                    column_homogeneous=True, halign=Gtk.Align.CENTER)
    grid.add_css_class("keyboard")
    body.append(grid)

    def refresh() -> None:
        dots.set_label("●" * len(digits) + "○" * max(0, 4 - len(digits)))

    def press(key: str) -> None:
        if key == "⌫":
            if digits:
                digits.pop()
        elif key == "OK":
            done("".join(digits))
            return
        elif len(digits) < length:
            digits.append(key)
        refresh()

    first = None
    for index, key in enumerate(["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "OK"]):
        button = Gtk.Button(label=key, width_request=size.px(96))
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               ["Delete" if key == "⌫" else key])
        button.connect("clicked", lambda _, key=key: press(key))
        grid.attach(button, index % 3, index // 3, 1, 1)
        first = first or button
    refresh()
    return body, first
