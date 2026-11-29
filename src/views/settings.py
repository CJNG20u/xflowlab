"""Profile addon management widgets."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gdk, GLib, Gtk

from ..addons import stored_manifest
from ..db import CINEMETA, Addon, ProfileData
from .profiles import entry_keys


SUBTITLE_SIZES = {0.5: "50%", 0.75: "Small", 1.0: "Default", 1.25: "Large",
                  1.5: "Extra large", 2.0: "200%"}


def subtitle_scale(profile: ProfileData) -> float:
    value = profile.get_setting("sub_scale", 1.0)
    if isinstance(value, (int, float)) and value in SUBTITLE_SIZES:
        return float(value)
    return 1.0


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


def addon_editor(save: Callable[[str], None], value: str = "") -> tuple[Gtk.Box, Gtk.Button]:
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
    entry = Gtk.Entry(text=value, placeholder_text="https://…/manifest.json", width_chars=38)
    body.append(entry)
    # "|" and "?" appear in configured addon links (e.g. provider lists).
    keys, first = entry_keys(entry, ":/.-_%~!$&'()*+,;=@[]|?", uppercase=False, space=False)
    body.append(keys)
    actions = Gtk.Box(spacing=16, halign=Gtk.Align.END)
    body.append(actions)
    paste = Gtk.Button(label="Paste", css_classes=["dialog-button"])

    def pasted(clipboard: Gdk.Clipboard, result: object) -> None:
        try:
            value = clipboard.read_text_finish(result)
        except GLib.Error:
            return
        if value is not None and entry.get_root() is not None:
            entry.set_text(value.strip())
            entry.set_position(-1)

    paste.connect("clicked", lambda *_: entry.get_clipboard().read_text_async(None, pasted))
    actions.append(paste)
    install = Gtk.Button(label="Install", css_classes=["dialog-button"])
    install.connect("clicked", lambda *_: save(entry.get_text()))
    entry.connect("activate", lambda *_: save(entry.get_text()))
    actions.append(install)
    return body, first
