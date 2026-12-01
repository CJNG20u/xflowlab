"""Shared TV components: the centred dialog and its pill buttons.

``TVDialog`` is a ``Gtk.Popover`` so the existing popover handling (Back closes it, D-pad moves
inside it, ``iter_popovers`` finds it) keeps working, but it is drawn as a floating rounded
panel in the middle of the screen over a dimmed backdrop instead of hanging off a widget.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from gi.repository import Gdk, GObject, Gtk, Pango

from .. import layout
from .common import ScrollBody

if TYPE_CHECKING:
    from .text_input import TextForm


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


class ModalPanel(Gtk.Box):
    """A centered overlay panel whose scrolling body leaves the action row in view."""

    __gsignals__ = {"closed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self, body: Gtk.Widget, actions: Gtk.Widget, *, title: str, message: str) -> None:
        size = layout.current
        margin = size.px(size.dialog_margin)
        super().__init__(orientation=Gtk.Orientation.VERTICAL, homogeneous=True)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(12),
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                        margin_start=margin, margin_end=margin,
                        margin_top=margin, margin_bottom=margin,
                        css_classes=["tv-text-dialog"])
        self.panel = panel
        viewport = Gtk.Overlay(child=Gtk.Box())
        viewport.add_overlay(panel)
        self.append(viewport)
        self.reserved = Gtk.Box(visible=False)
        self.append(self.reserved)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(14))
        for label, style in ((title, "dialog-title"), (message, "dialog-message")):
            if label:
                content.append(Gtk.Label(label=label, xalign=0, wrap=True, max_width_chars=48,
                                         wrap_mode=Pango.WrapMode.WORD_CHAR, css_classes=[style]))
        content.append(body)
        scroll = ScrollBody(content)
        scroll.set_propagate_natural_height(True)
        scroll.set_propagate_natural_width(True)
        scroll.viewport.set_scroll_to_focus(True)
        panel.append(scroll)
        panel.append(actions)

    def popdown(self) -> None:
        self.emit("closed")


class TextDialog(ModalPanel):
    def __init__(self, body: TextForm, *, title: str, message: str) -> None:
        super().__init__(body, body.actions, title=title, message=message)
        self.form = body
        # KWin may overlay the fullscreen surface without reporting the overlap.
        body.entry.bind_property("native-panel", self.reserved, "visible",
                                 GObject.BindingFlags.SYNC_CREATE)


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
