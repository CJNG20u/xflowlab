"""GTK entries with KWin activation and a remote-friendly fallback."""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from gi.repository import Gio, GLib, GObject, Gtk

from .. import layout
from .tv import action_row, dialog_button

BUS_NAME = "org.kde.KWin"
OBJECT_PATH = "/VirtualKeyboard"
INTERFACE = "org.kde.kwin.VirtualKeyboard"
PROPERTIES = "org.freedesktop.DBus.Properties"
LETTERS = ("1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm")
SYMBOLS = ("1234567890", "!@#$%^&*()", "-_=+[]{}|", ":;'\"<>,.?/\\" + "`~")


def native_configured(properties: dict[str, bool | int]) -> bool:
    # Plasma 6.7+ replaced the enabled flag with a visibility mode (0 = Never).
    return bool(properties.get("available")
                and properties.get("mode", properties.get("enabled", False)))


def native_available(properties: dict[str, bool | int]) -> bool:
    # GTK can bind text-input-v3 on first entry focus, after KWin sampled client
    # support on surface focus. KWin still activates the text input context.
    return native_configured(properties) and bool(
        properties.get("activeClientSupportsTextInput") or properties.get("active"))


def kwin_call(interface: str, method: str, args: GLib.Variant | None,
              reply: Callable[[Any], None]) -> None:
    """Use the session bus without waiting on GTK's main thread."""
    def connected(_source: object, result: Gio.AsyncResult) -> None:
        try:
            bus = Gio.bus_get_finish(result)
        except GLib.Error:
            reply(None)
            return

        def finished(connection: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
            try:
                value = connection.call_finish(result).unpack()
            except GLib.Error:
                value = None
            reply(value)

        bus.call(BUS_NAME, OBJECT_PATH, interface, method, args, None,
                 Gio.DBusCallFlags.NO_AUTO_START, 1000, None, finished)

    Gio.bus_get(Gio.BusType.SESSION, None, connected)


def kwin_properties(reply: Callable[[dict[str, bool | int]], None]) -> None:
    kwin_call(PROPERTIES, "GetAll", GLib.Variant("(s)", (INTERFACE,)),
              lambda result: reply(result[0] if result else {}))


class TextEntry(Gtk.Entry):
    """Leave editing, preedit and clipboard shortcuts with the standard GTK entry."""

    native_panel = GObject.Property(type=bool, default=False)

    def __init__(self, *, text: str = "", placeholder: str, max_length: int = 0,
                 masked: bool = False, purpose: Gtk.InputPurpose = Gtk.InputPurpose.FREE_FORM,
                 numeric: bool = False, decimal: bool = False) -> None:
        super().__init__(text=text, placeholder_text=placeholder, max_length=max_length,
                         visibility=not masked, width_chars=24)
        self.update_property([Gtk.AccessibleProperty.LABEL], [placeholder])
        self.set_input_purpose(Gtk.InputPurpose.PIN if masked and numeric else
                               Gtk.InputPurpose.PASSWORD if masked else
                               Gtk.InputPurpose.NUMBER if decimal else
                               Gtk.InputPurpose.DIGITS if numeric else purpose)
        if masked or purpose == Gtk.InputPurpose.URL:
            self.set_input_hints(Gtk.InputHints.PRIVATE | Gtk.InputHints.NO_SPELLCHECK)
        self.set_position(-1)
        self.keys = FallbackKeyboard(self, numeric=numeric, decimal=decimal)
        self._request = 0
        self._opening = False
        self._back_pending = False
        self.connect("activate", lambda _: self.open_keyboard())
        self.connect("unmap", lambda _: self.cancel_keyboard())

    def focused(self) -> bool:
        root = self.get_root()
        focus = root.get_focus() if root else None
        return focus is not None and (focus is self or focus.is_ancestor(self))

    def on_wayland(self) -> bool:
        return self.get_display().__gtype__.name == "GdkWaylandDisplay"

    def open_keyboard(self) -> None:
        if self.keys.get_visible():
            self.keys.first.grab_focus()
            return
        if self._opening or self._back_pending or self.native_panel:
            return
        if not self.on_wayland():
            self.keys.open()
            return
        self._opening = True
        self._request += 1
        request = self._request

        def current() -> bool:
            root = self.get_root()
            return (request == self._request and not self._back_pending
                    and isinstance(root, Gtk.Window) and root.is_active() and self.focused())

        def selected(properties: dict[str, bool | int], *, settled: bool = False) -> None:
            if not current():
                stop()
            elif properties.get("visible"):
                self.native_panel = True
                self._opening = False
                schedule(250)
            elif native_available(properties):
                self.native_panel = True
                kwin_call(INTERFACE, "forceActivate", None, activated)
            elif not settled and native_configured(properties):
                # Give the compositor a turn to register the freshly focused entry.
                def recheck() -> bool:
                    if current():
                        kwin_properties(lambda latest: selected(latest, settled=True))
                    else:
                        stop()
                    return GLib.SOURCE_REMOVE

                GLib.timeout_add(125, recheck)
            else:
                fallback()

        def activated(result: Any) -> None:
            if not current():
                stop()
            elif result is None:
                fallback()
            else:
                # A successful reply only acknowledges the request. Some IMs
                # have no panel and a newly started panel can take time to map.
                schedule(125)

        def stop() -> None:
            if request == self._request and not self._back_pending:
                self._opening = self.native_panel = False

        def fallback() -> None:
            stop()
            if current():
                self.keys.open()

        def inspect() -> bool:
            if current():
                kwin_properties(verified)
            else:
                stop()
            return GLib.SOURCE_REMOVE

        def schedule(delay: int) -> None:
            GLib.timeout_add(delay, inspect)

        attempts = 0

        def verified(properties: dict[str, bool | int]) -> None:
            nonlocal attempts
            if not current():
                stop()
            elif properties.get("visible"):
                self._opening = False
                schedule(250)
            elif not self._opening:
                stop()  # the native keyboard was dismissed
            elif attempts < 7:
                attempts += 1
                schedule(125)
            else:
                fallback()

        kwin_properties(selected)

    def cancel_keyboard(self) -> None:
        self._request += 1
        self._opening = self._back_pending = self.native_panel = False
        self.keys.set_visible(False)

    def dismiss_keyboard(self, focus: Gtk.Widget) -> None:
        # A non-entry focus disables the GTK Wayland text-input context.
        focus.grab_focus()
        self.cancel_keyboard()

    def back(self, after: Callable[[], None], dismiss_to: Gtk.Widget) -> None:
        if self.keys.get_visible():
            self.keys.close()
            return
        if self._back_pending:
            return
        if not self.focused() or not self.on_wayland():
            after()
            return
        request = self._request
        self._back_pending = True

        def checked(properties: dict[str, bool | int]) -> None:
            if request != self._request:
                return
            if not self.get_mapped():
                self.cancel_keyboard()
            elif self._opening or properties.get("visible") or (not properties and self.native_panel):
                self.dismiss_keyboard(dismiss_to)
            else:
                self.cancel_keyboard()
                after()

        kwin_properties(checked)

    def paste(self) -> None:
        delegate = self.get_delegate()
        if isinstance(delegate, Gtk.Text):
            delegate.emit("paste-clipboard")


class FallbackKeyboard(Gtk.Box):
    def __init__(self, entry: TextEntry, *, numeric: bool, decimal: bool) -> None:
        size = layout.current
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(8),
                         visible=False, css_classes=["keyboard"])
        self.entry = entry
        self.shift = False
        self.symbols = False
        self.characters: list[list[Gtk.Button]] = []
        self.rows: list[list[Gtk.Widget]] = []
        row_contents = (("123", "456", "789", "0." if decimal else "0") if numeric else LETTERS)
        for index, chars in enumerate(row_contents):
            count = len(chars) if numeric else max(len(chars), len(SYMBOLS[index]))
            row = self.add_row()
            buttons = [self.key(row, char, self.insert)
                       for char in chars.ljust(count)]
            self.characters.append(buttons)
        self.first = self.characters[0][0]
        tools = self.add_row()
        if not numeric:
            self.shift_key = self.key(tools, "Shift", self.toggle_shift)
            self.symbol_key = self.key(tools, "Symbols", self.toggle_symbols)
            self.key(tools, "Space", lambda _: self.insert_text(" "))
        backspace = self.key(tools, "⌫", self.delete)
        backspace.update_property([Gtk.AccessibleProperty.LABEL], ["Backspace"])
        self.key(tools, "Clear", lambda _: self.entry.set_text(""))
        self.key(tools, "Paste", lambda _: self.entry.paste())
        self.key(tools, "Done", lambda _: self.close())
        if not numeric:
            self.refresh()

    def add_row(self) -> Gtk.Box:
        row = Gtk.Box(spacing=layout.current.px(8), homogeneous=True)
        self.append(row)
        self.rows.append([])
        return row

    def key(self, row: Gtk.Box, label: str, action: Callable[[Gtk.Button], None]) -> Gtk.Button:
        button = Gtk.Button(label=label, width_request=layout.current.px(56))
        button.connect("clicked", action)
        row.append(button)
        self.rows[-1].append(button)
        return button

    def open(self) -> None:
        self.set_visible(True)
        # Take focus away from GTK's text-input context before the next frame.
        self.first.grab_focus()

    def close(self) -> None:
        self.entry.grab_focus()
        self.set_visible(False)

    def refresh(self) -> None:
        for chars, buttons in zip(SYMBOLS if self.symbols else LETTERS, self.characters):
            for index, button in enumerate(buttons):
                char = chars[index:index + 1]
                button.set_label(char.upper() if self.shift else char)
                button.set_visible(bool(char))
        self.shift_key.set_label("Lowercase" if self.shift else "Shift")
        self.symbol_key.set_label("ABC" if self.symbols else "Symbols")

    def toggle_shift(self, _button: Gtk.Button) -> None:
        self.symbols = False
        self.shift = not self.shift
        self.refresh()

    def toggle_symbols(self, _button: Gtk.Button) -> None:
        self.symbols = not self.symbols
        self.refresh()

    def insert(self, button: Gtk.Button) -> None:
        self.insert_text(button.get_label())

    def insert_text(self, text: str) -> None:
        self.entry.delete_selection()
        self.entry.set_position(self.entry.insert_text(text, self.entry.get_position()))

    def delete(self, _button: Gtk.Button) -> None:
        if self.entry.get_selection_bounds():
            self.entry.delete_selection()
        elif self.entry.get_position() > 0:
            position = self.entry.get_position()
            self.entry.delete_text(position - 1, position)


class TextForm(Gtk.Box):
    def __init__(self, entry: TextEntry, save: Callable[[], None], *,
                 submit: str = "Save", extra: list[Gtk.Button] | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=layout.current.px(14))
        self.entry = entry
        self.append(entry)
        self.append(entry.keys)
        self.cancel = Gtk.Button(label="Cancel", css_classes=["dialog-button"])
        self.actions = action_row([
            self.cancel, dialog_button("Paste", entry.paste), *(extra or []),
            dialog_button(submit, save),
        ])


def text_editor(value: str, save: Callable[[str], None], *, placeholder: str = "Profile name",
                max_length: int = 40, masked: bool = False, numeric: bool = False,
                decimal: bool = False, purpose: Gtk.InputPurpose = Gtk.InputPurpose.FREE_FORM,
                submit: str = "Save") -> tuple[TextForm, TextEntry]:
    entry = TextEntry(text=value, placeholder=placeholder, max_length=max_length,
                      masked=masked, numeric=numeric, decimal=decimal, purpose=purpose)
    return TextForm(entry, lambda: save(entry.get_text()), submit=submit), entry
