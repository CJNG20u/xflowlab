"""Profile addon management widgets."""
from __future__ import annotations

from gi.repository import Gtk

from ..addons import stored_manifest
from ..db import CINEMETA, Addon, ProfileData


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
