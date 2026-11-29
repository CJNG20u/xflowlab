"""Profile addon management widgets."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gdk, GLib, Gtk

from ..addons import stored_manifest
from ..db import CINEMETA, Addon


def addon_row(addon: Addon) -> Gtk.Button:
    manifest = stored_manifest(addon)
    name = manifest["name"] if manifest else ("Cinemeta" if addon.url == CINEMETA else addon.url)
    status = "Enabled" if addon.enabled else "Disabled"
    if manifest:
        types = ", ".join(manifest["types"])
        status = " · ".join(part for part in (manifest["version"], types, status) if part)
    button = Gtk.Button()
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
    body.append(Gtk.Label(label=name, xalign=0, wrap=True))
    body.append(Gtk.Label(label=status, xalign=0))
    button.set_child(body)
    return button


def addon_editor(save: Callable[[str], None], value: str = "") -> tuple[Gtk.Box, Gtk.Entry]:
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    entry = Gtk.Entry(text=value, placeholder_text="https://…/manifest.json", width_chars=38)
    body.append(Gtk.Label(label="Addon manifest URL", xalign=0))
    body.append(entry)
    paste = Gtk.Button(label="Paste")

    def pasted(clipboard: Gdk.Clipboard, result: object) -> None:
        try:
            value = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if value is not None and entry.get_root() is not None:
            entry.set_text(value.strip())
            entry.grab_focus()
            entry.set_position(-1)

    paste.connect("clicked", lambda *_: entry.get_clipboard().read_text_async(None, pasted))
    body.append(paste)
    install = Gtk.Button(label="Install")
    install.connect("clicked", lambda *_: save(entry.get_text()))
    entry.connect("activate", lambda *_: save(entry.get_text()))
    body.append(install)
    return body, entry
