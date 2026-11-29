"""Fullscreen remote-first application shell."""
from __future__ import annotations

import time
from collections.abc import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from .navigation import Back, BackPolicy, move_focus  # noqa: E402
from .remote_input import Action, RemoteInput, iter_popovers  # noqa: E402
from .theme import themed_css  # noqa: E402

SECTIONS = ("Home", "Search", "Library", "Settings")
DIRECTIONS = {Action.DPAD_UP: "up", Action.DPAD_DOWN: "down",
              Action.DPAD_LEFT: "left", Action.DPAD_RIGHT: "right"}
GTK_DIRECTIONS = {"up": Gtk.DirectionType.UP, "down": Gtk.DirectionType.DOWN,
                  "left": Gtk.DirectionType.LEFT, "right": Gtk.DirectionType.RIGHT}


class CinemaWindow(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, *, enable_cec: bool = True) -> None:
        super().__init__(application=application, title="xCinemaLab")
        self.set_default_size(1280, 720)
        self.fullscreen()
        self.policy = BackPolicy()
        self.player_stop: Callable[[], None] | None = None
        self.dialog: Gtk.Window | None = None
        self.exit_toast: Adw.Toast | None = None
        self.pages: dict[str, Adw.NavigationPage] = {}
        self.cards: dict[str, list[Gtk.Button]] = {}
        self.last_focus: dict[str, Gtk.Widget] = {}
        self.sidebar: list[Gtk.Button] = []
        self.nav = Adw.NavigationView()
        self.nav.set_hexpand(True)
        self.nav.set_animate_transitions(False)
        self.nav.set_pop_on_escape(False)
        self.toast = Adw.ToastOverlay()
        root = Gtk.Box(spacing=32)
        for edge in ("top", "bottom", "start", "end"):
            getattr(root, "set_margin_" + edge)(36)
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        side.set_size_request(180, -1)
        root.append(side)
        root.append(self.nav)
        self.toast.set_child(root)
        self.set_content(self.toast)
        for name in SECTIONS:
            button = Gtk.Button(label=name)
            button.connect("clicked", lambda _b, name=name: self.open_section(name))
            side.append(button)
            self.sidebar.append(button)
            self.make_page(name)
        self.nav.push(self.pages["Home"])
        self.nav.connect("notify::visible-page", self.on_page)
        self.remote = RemoteInput(self, self.handle_action, enable_cec=enable_cec)
        self.connect("close-request", self.on_close)
        self.connect("map", lambda *_: self.restore_focus())
        self.connect("notify::focus-widget", self.remember_focus)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self.css = Gtk.CssProvider()
        self.css.load_from_data(themed_css("""
            window { background: #0B0E14; }
            button { font-size: 22px; padding: 12px; }
            button:focus { outline: 3px solid #1E90FF; outline-offset: 2px; }
            .poster { background: rgba(16,20,28,1); border-radius: 12px; }
            .section-title { font-size: 32px; font-weight: bold; }
        """).encode())
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def make_page(self, name: str) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        title = Gtk.Label(label=name, xalign=0)
        title.add_css_class("section-title")
        body.append(title)
        row = Gtk.Box(spacing=18)
        body.append(row)
        buttons = []
        for label in (("Movie 1", "Movie 2", "Series 1") if name == "Home" else ("Coming soon",)):
            card = Gtk.Button(label=label)
            if name == "Home":
                card.set_size_request(140, 210)
                card.add_css_class("poster")
            card.connect("clicked", lambda *_: self.toast.add_toast(Adw.Toast.new("Coming soon")))
            row.append(card)
            buttons.append(card)
        self.cards[name] = buttons
        page = Adw.NavigationPage.new(body, name)
        page.set_tag(name)
        self.pages[name] = page
        self.nav.add(page)

    def section(self) -> str:
        return self.nav.get_visible_page().get_tag()

    def remember_focus(self, *_args: object) -> None:
        focus = self.get_focus()
        if focus in self.cards.get(self.section(), []):
            self.last_focus[self.section()] = focus

    def restore_focus(self) -> None:
        name = self.section()
        self.last_focus.get(name, self.cards[name][0]).grab_focus()

    def on_page(self, *_args: object) -> None:
        self.reset_exit()
        self.restore_focus()

    def open_section(self, name: str) -> None:
        self.reset_exit()
        if name != self.section():
            if self.section() != "Home":
                self.nav.pop_to_tag("Home")
            if name != "Home":
                self.nav.push_by_tag(name)
        self.restore_focus()

    def reset_exit(self) -> None:
        self.policy.reset()
        if self.exit_toast is not None:
            self.exit_toast.dismiss()
            self.exit_toast = None

    def context_menu(self, card: Gtk.Button) -> None:
        pop = Gtk.Popover()
        pop.set_parent(card)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for label in ("Add/Remove Library", "Mark watched"):
            button = Gtk.Button(label=label)
            button.connect("clicked", lambda *_: pop.popdown())
            box.append(button)
        pop.set_child(box)
        pop.connect("closed", lambda *_: (pop.unparent(), card.grab_focus()))
        pop.popup()
        box.get_first_child().grab_focus()

    def show_dialog(self, dialog: Gtk.Window) -> None:
        self.dialog = dialog
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        self.remote.attach_back_controller(dialog)
        dialog.connect("close-request", self.dialog_closed)
        dialog.present()

    def dialog_closed(self, *_args: object) -> bool:
        self.dialog = None
        self.restore_focus()
        return False

    def handle_back(self) -> None:
        pop = next((p for p in iter_popovers(self) if p.get_visible()), None)
        result = self.policy.decide(time.monotonic(), overlay=pop is not None or self.dialog is not None,
                                    playing=self.player_stop is not None,
                                    depth=self.nav.get_navigation_stack().get_n_items())
        if result == Back.CLOSE_OVERLAY:
            if pop is not None:
                pop.popdown()
            elif self.dialog is not None:
                self.dialog.close()
        elif result == Back.STOP_PLAYER:
            stop, self.player_stop = self.player_stop, None
            if stop is not None:
                stop()
            self.restore_focus()
        elif result == Back.POP:
            self.nav.pop()
        elif result == Back.EXIT:
            self.close()
        else:
            if self.exit_toast is not None:
                self.exit_toast.dismiss()
            self.exit_toast = Adw.Toast.new("Press Back again to exit")
            self.exit_toast.set_timeout(2)
            self.toast.add_toast(self.exit_toast)

    def handle_action(self, action: Action, digit: int | None = None) -> bool:
        if action == Action.BACK:
            self.handle_back()
            return True
        self.reset_exit()
        root = self.dialog or self
        focus = root.get_focus()
        pop = next((p for p in iter_popovers(self) if p.get_visible()), None)
        if action in DIRECTIONS:
            direction = DIRECTIONS[action]
            if pop is not None or self.dialog is not None:
                (pop or root).child_focus(GTK_DIRECTIONS[direction])
                return True
            cards = self.cards[self.section()]
            zone = "sidebar" if focus in self.sidebar else "content"
            items = self.sidebar if zone == "sidebar" else cards
            index = items.index(focus) if focus in items else 0
            zone, index = move_focus(zone, index, direction, len(cards), SECTIONS.index(self.section()))
            (self.sidebar if zone == "sidebar" else cards)[index].grab_focus()
            return True
        if action == Action.OK_SHORT:
            if isinstance(focus, Gtk.Button):
                focus.emit("clicked")
            return True
        if action == Action.OK_LONG:
            if self.section() == "Home" and focus in self.cards["Home"] and pop is None:
                self.remote.after_ok_release(lambda: self.context_menu(focus))
            return True
        return False

    def on_close(self, *_args: object) -> bool:
        self.remote.close()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self.css)
        return False
