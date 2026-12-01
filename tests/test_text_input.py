"""GTK allocation and keyboard selection on the shared text input controls."""
import time

import pytest


@pytest.fixture
def gtk():
    pytest.importorskip("gi").require_version("Gtk", "4.0")
    from gi.repository import Gdk, GLib, Gtk

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")
    return Gdk, GLib, Gtk


def wait_for(glib, condition):
    context = glib.MainContext.default()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if condition():
            return
        time.sleep(0.01)
    pytest.fail("GTK did not reach expected state")


@pytest.mark.parametrize("width,height", [(1280, 720), (1920, 1080), (3840, 2160), (1536, 864)])
def test_text_dialog_fits_logical_display(gtk, width, height):
    from src import layout
    from src.theme import Appearance, themed_css
    from src.views.text_input import text_editor
    from src.views.tv import TextDialog

    gdk, glib, Gtk = gtk
    display = gdk.Display.get_default()
    original_scale = layout.current.scale
    scale = layout.scale_for(width, height)
    layout.set_scale(scale)
    provider = Gtk.CssProvider()
    provider.load_from_data(themed_css(Appearance(reduce_motion=True), scale).encode())
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    window = Gtk.Window(default_width=width, default_height=height)
    form, entry = text_editor("", lambda _: None, submit="Install")
    dialog = TextDialog(form, title="Install addon", message="Addon manifest URL")
    overlay = Gtk.Overlay(child=Gtk.Box())
    overlay.set_size_request(width, height)
    overlay.add_overlay(dialog)
    window.set_child(overlay)
    try:
        window.present()
        wait_for(glib, lambda: entry.get_mapped() and entry.get_height() > 0)
        entry.keys.open()
        wait_for(glib, lambda: entry.keys.first.get_height() > 0)
        assert (overlay.get_width(), overlay.get_height()) == (width, height)

        def bounds(widget):
            ok, rect = widget.compute_bounds(overlay)
            assert ok
            margin = layout.current.px(layout.current.dialog_margin)
            assert margin - 1 <= rect.get_x() < rect.get_x() + rect.get_width() <= width - margin + 1
            assert margin - 1 <= rect.get_y() < rect.get_y() + rect.get_height() <= height - margin + 1
            return rect

        rect = bounds(dialog.panel)
        assert rect.get_x() + rect.get_width() / 2 == pytest.approx(width / 2, abs=1)
        assert rect.get_y() + rect.get_height() / 2 == pytest.approx(height / 2, abs=1)
        layout_including_keyboard = bounds(entry.keys)
        assert layout_including_keyboard.get_y() + layout_including_keyboard.get_height() <= bounds(
            form.actions).get_y()
        bounds(form.cancel)
        bounds(form.actions.get_last_child())
        entry.keys.toggle_symbols(entry.keys.symbol_key)
        assert entry.keys.characters[2][-1].get_label() == "|"
        assert entry.keys.characters[3][-1].get_label() == "~"
        entry.keys.toggle_shift(entry.keys.shift_key)
        assert entry.keys.characters[1][0].get_label() == "Q"
        entry.keys.close()
        entry.native_panel = True
        footer = form.actions.get_last_child()
        wait_for(glib, lambda: bounds(footer).get_y() + bounds(footer).get_height() < height / 2)
        assert bounds(dialog.panel).get_y() + bounds(dialog.panel).get_height() < height / 2
    finally:
        window.destroy()
        Gtk.StyleContext.remove_provider_for_display(display, provider)
        layout.set_scale(original_scale)


@pytest.mark.parametrize(("properties", "native"), [
    ({}, False),
    ({"available": True, "enabled": False, "activeClientSupportsTextInput": True}, False),
    ({"available": True, "mode": 1, "activeClientSupportsTextInput": False}, False),
    ({"available": True, "mode": 0, "activeClientSupportsTextInput": True}, False),
    ({"available": True, "enabled": True, "activeClientSupportsTextInput": True}, True),
    ({"available": True, "mode": 2, "activeClientSupportsTextInput": True}, True),
    ({"available": True, "mode": 1, "activeClientSupportsTextInput": False, "active": True}, True),
])
def test_keyboard_selection_and_back(gtk, monkeypatch, properties, native):
    from src.views import text_input
    from src.views.tv import TextDialog

    _, glib, Gtk = gtk
    window = Gtk.Window(default_width=1280, default_height=720)
    form, entry = text_input.text_editor("", lambda _: None)
    window.set_child(TextDialog(form, title="Profile", message=""))
    window.present()
    try:
        assert entry.grab_focus()
        wait_for(glib, window.is_active)
        monkeypatch.setattr(entry, "on_wayland", lambda: True)
        current = properties.copy()
        calls = []
        monkeypatch.setattr(text_input, "kwin_properties", lambda reply: reply(current))

        def activate(_interface, method, _arguments, reply):
            calls.append(method)
            current["visible"] = True
            reply(())

        monkeypatch.setattr(text_input, "kwin_call", activate)
        entry.emit("activate")
        wait_for(glib, lambda: entry.keys.get_visible() or bool(calls))
        assert calls == (["forceActivate"] if native else [])
        assert entry.keys.get_visible() is not native
        assert entry.native_panel is native
        backed = []
        entry.back(lambda: backed.append(True), form.cancel)
        assert not backed
        assert not entry.keys.get_visible()
        if native:
            assert window.get_focus() is form.cancel
        else:
            assert entry.focused()
        current["visible"] = False
        entry.back(lambda: backed.append(True), form.cancel)
        assert backed == [True]
    finally:
        window.destroy()


def test_paste_into_masked_field_with_fallback_open(gtk):
    from src.views.text_input import text_editor
    from src.views.tv import TextDialog

    gdk, glib, Gtk = gtk
    window = Gtk.Window(default_width=1280, default_height=720)
    form, entry = text_editor("old", lambda _: None, masked=True)
    window.set_child(TextDialog(form, title="API key", message=""))
    window.present()
    clipboard = entry.get_clipboard()
    try:
        wait_for(glib, window.is_active)
        assert clipboard.set_content(gdk.ContentProvider.new_for_value("example-key"))
        entry.select_region(0, -1)
        entry.keys.open()
        paste = next(button for button in entry.keys.rows[-1] if button.get_label() == "Paste")
        paste.emit("clicked")
        wait_for(glib, lambda: entry.get_text() == "example-key")
        assert not entry.get_visibility()
        assert window.get_focus() is entry.keys.first
    finally:
        clipboard.set_content(None)
        window.destroy()
