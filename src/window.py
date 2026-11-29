"""Fullscreen remote-first application shell."""
from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .addons import AddonClient, AddonError, manifest_url, stored_manifest  # noqa: E402
from .db import Addon, Database, Profile, ProfileData  # noqa: E402
from .navigation import Back, BackPolicy, move_focus  # noqa: E402
from .remote_input import Action, RemoteInput, iter_popovers  # noqa: E402
from .theme import themed_css  # noqa: E402

from .views.profiles import COLUMNS, avatar, grid_index, name_editor, profile_grid  # noqa: E402

from .views.settings import addon_editor, addon_row  # noqa: E402

Result = TypeVar("Result")
log = logging.getLogger(__name__)

SECTIONS = ("Home", "Search", "Library", "Settings")
DIRECTIONS = {Action.DPAD_UP: "up", Action.DPAD_DOWN: "down",
              Action.DPAD_LEFT: "left", Action.DPAD_RIGHT: "right"}
GTK_DIRECTIONS = {"up": Gtk.DirectionType.UP, "down": Gtk.DirectionType.DOWN,
                  "left": Gtk.DirectionType.LEFT, "right": Gtk.DirectionType.RIGHT}


class CinemaWindow(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, *, enable_cec: bool = True,
                 database: Database | None = None) -> None:
        super().__init__(application=application, title="xCinemaLab")
        self.set_default_size(1280, 720)
        self.fullscreen()
        self.database = database if database is not None else Database()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.addon_client = AddonClient()
        self.addon_worker = ThreadPoolExecutor(max_workers=1)
        self.addon_job: Future | None = None
        self.closed = False
        self.profiles: list[Profile] = []
        self.active_profile: ProfileData | None = None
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
        self.side = side
        side.set_visible(False)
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
        self.build_page("Loading", [self.button("Retry", self.load_profiles)])
        self.nav.push_by_tag("Loading")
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
            .profile-avatar { min-width: 68px; min-height: 68px; border-radius: 34px;
                              font-size: 30px; color: white; }
            .poster { background: rgba(16,20,28,1); border-radius: 12px; }
            .section-title { font-size: 32px; font-weight: bold; }
        """).encode())
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.load_profiles()

    @staticmethod
    def button(label: str, callback: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _: callback())
        return button

    def run_db(self, job: Callable[[], Result], done: Callable[[Result], None]) -> None:
        if self.busy:
            return
        self.busy = True

        def finish(future: Future[Result]) -> bool:
            if self.closed:
                return GLib.SOURCE_REMOVE
            self.busy = False
            try:
                result = future.result()
            except Exception as error:
                log.exception("Database operation failed")
                self.toast.add_toast(Adw.Toast.new(str(error)))
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        self.worker.submit(job).add_done_callback(lambda future: GLib.idle_add(finish, future))

    def load_profiles(self) -> None:
        self.run_db(self.database.initialize, self.choose_initial_profile)

    def choose_initial_profile(self, profiles: list[Profile]) -> None:
        self.profiles = profiles
        if len(profiles) == 1:
            self.switch_profile(profiles[0])
        else:
            self.active_profile = None
            self.side.set_visible(False)
            buttons = [avatar(profile) for profile in profiles]
            for button, profile in zip(buttons, profiles):
                button.connect("clicked", lambda _, profile=profile: self.switch_profile(profile))
            self.build_page("Choose a profile", buttons, grid=True)
            self.nav.replace([self.pages["Choose a profile"]])

    def switch_profile(self, profile: Profile) -> None:
        self.active_profile = self.database.for_profile(profile.id)
        self.last_focus.clear()
        self.side.set_visible(True)
        self.nav.replace([self.pages["Home"]])
        self.restore_focus()

    def build_page(self, name: str, buttons: list[Gtk.Button], *, grid: bool = False,
                   note: str = "") -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        title = Gtk.Label(label=name, xalign=0)
        title.add_css_class("section-title")
        body.append(title)
        if note:
            body.append(Gtk.Label(label=note, xalign=0, wrap=True, selectable=False))
        if grid:
            body.append(profile_grid(buttons))
        else:
            row = Gtk.Box(spacing=18)
            body.append(row)
            for button in buttons:
                row.append(button)
        self.cards[name] = buttons
        self.last_focus.pop(name, None)
        if name in self.pages:
            self.pages[name].set_child(body)
            if self.section() == name:
                self.restore_focus()
        else:
            page = Adw.NavigationPage.new(body, name)
            page.set_tag(name)
            self.pages[name] = page
            self.nav.add(page)

    def make_page(self, name: str) -> None:
        if name == "Settings":
            self.build_page(name, [
                self.button("Profiles", self.open_profiles),
                self.button("Back up", self.backup),
                self.button("Restore", self.confirm_restore),
                self.button("Addons", self.open_addons),
            ], note=f"Database backup file: {self.database.backup_path}")
            return
        buttons = []
        labels = ("Movie 1", "Movie 2", "Series 1") if name == "Home" else ("Coming soon",)
        for label in labels:
            card = self.button(label, lambda: self.toast.add_toast(Adw.Toast.new("Coming soon")))
            if name == "Home":
                card.set_size_request(140, 210)
                card.add_css_class("poster")
            buttons.append(card)
        self.build_page(name, buttons)

    def open_addons(self) -> None:
        self.render_addons([], "Loading addons…", loading=True)
        self.nav.push_by_tag("Addons")
        self.load_addons()

    def render_addons(self, addons: list[Addon], note: str = "", *,
                      retry: Callable[[], None] | None = None,
                      selected: int | None = None, loading: bool = False) -> None:
        install = self.button("Install by URL", self.edit_addon_url)
        buttons = [install]
        if retry is not None:
            buttons.append(self.button("Retry", retry))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        title = Gtk.Label(label="Addons", xalign=0)
        title.add_css_class("section-title")
        body.append(title)
        if note or not addons:
            body.append(Gtk.Label(label=note or "No addons installed.", xalign=0, wrap=True))
        listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        focus = install
        for index, addon in enumerate(addons):
            row = addon_row(addon)
            row.connect("clicked", self.addon_actions, addon, index, len(addons))
            buttons.append(row)
            if addon.id == selected:
                focus = row
        for button in buttons:
            listing.append(button)
        scroll = Gtk.ScrolledWindow(vexpand=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(Gtk.Viewport(child=listing, scroll_to_focus=True))
        body.append(scroll)
        if loading:
            focus = self.button("Back", self.handle_back)
            body.append(focus)
            listing.set_sensitive(False)
            buttons = [focus]
        elif retry is not None:
            focus = buttons[1]
        self.cards["Addons"] = buttons
        self.last_focus["Addons"] = focus
        if "Addons" in self.pages:
            self.pages["Addons"].set_child(body)
            if self.section() == "Addons":
                focus.grab_focus()
        else:
            page = Adw.NavigationPage.new(body, "Addons")
            page.set_tag("Addons")
            self.pages["Addons"] = page
            self.nav.add(page)

    def run_addon_job(self, job: Callable[[], Result], done: Callable[[Result], None],
                      failed: Callable[[str], None]) -> None:
        profile = self.active_profile

        def finish(future: Future[Result]) -> bool:
            if (self.closed or self.addon_job is not future or self.active_profile is not profile
                    or self.section() != "Addons"):
                return GLib.SOURCE_REMOVE
            try:
                result = future.result()
            except AddonError as error:
                failed(str(error))
            except Exception:
                log.exception("Addon operation failed")
                failed("Could not update addons.")
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        if self.addon_job is not None:
            self.addon_job.cancel()
        self.addon_job = self.addon_worker.submit(job)
        self.addon_job.add_done_callback(lambda future: GLib.idle_add(finish, future))

    def load_addons(self, selected: int | None = None) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def loaded(addons: list[Addon]) -> None:
            missing = [addon for addon in addons if stored_manifest(addon) is None]
            if not missing:
                self.render_addons(addons, selected=selected)
                return
            self.render_addons(addons, "Loading addon details…", loading=True)

            def hydrate() -> tuple[list[Addon], bool]:
                failed = False
                for addon in missing:
                    try:
                        manifest = self.addon_client.fetch_manifest(addon.url)
                    except AddonError:
                        failed = True
                    else:
                        profile.update_addon_manifest(addon, json.dumps(manifest))
                return profile.list_addons(), failed

            def hydrated(result: tuple[list[Addon], bool]) -> None:
                updated, failed = result
                self.render_addons(updated, "Some addon details could not be loaded." if failed else "",
                                   retry=self.load_addons if failed else None, selected=selected)

            self.run_addon_job(hydrate, hydrated, lambda error: self.render_addons(
                addons, error, retry=self.load_addons))

        self.render_addons([], "Loading addons…", loading=True)
        self.run_addon_job(profile.list_addons, loaded, lambda error: self.render_addons(
            [], error, retry=self.load_addons))

    def edit_addon_url(self, value: str = "") -> None:
        body, entry = addon_editor(self.install_addon, value)
        self.show_popover(self.cards["Addons"][0], body, entry)

    def install_addon(self, value: str) -> None:
        self.close_popover()

        def change(profile: ProfileData) -> None:
            url = manifest_url(value)
            manifest = self.addon_client.fetch_manifest(url)
            profile.install_addon(url, json.dumps(manifest))

        self.change_addons(change, note="Installing addon…",
                           retry=lambda: self.edit_addon_url(value))

    def change_addons(self, change: Callable[[ProfileData], None], *,
                      selected: int | None = None, note: str = "Updating addons…",
                      retry: Callable[[], None] | None = None) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def job() -> list[Addon]:
            change(profile)
            return profile.list_addons()

        def failed(error: str) -> None:
            def show(addons: list[Addon]) -> None:
                self.render_addons(addons, error, retry=retry or (lambda: self.change_addons(
                    change, selected=selected, note=note)))

            self.run_addon_job(profile.list_addons, show, lambda _: show([]))

        self.render_addons([], note, loading=True)
        self.run_addon_job(job, lambda addons: self.render_addons(
            addons, selected=selected), failed)

    def addon_actions(self, anchor: Gtk.Button, addon: Addon, index: int, count: int) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)

        def apply(change: Callable[[ProfileData], None], selected: int | None = addon.id) -> None:
            self.close_popover()
            self.change_addons(change, selected=selected)

        toggle = self.button("Disable" if addon.enabled else "Enable",
                             lambda: apply(lambda profile: profile.toggle_addon(addon.id)))
        body.append(toggle)
        for label, offset in (("Move up", -1), ("Move down", 1)):
            if 0 <= index + offset < count:
                body.append(self.button(label, lambda offset=offset: apply(
                    lambda profile: profile.move_addon(addon.id, offset))))
        body.append(self.button("Remove", lambda: self.confirm(
            anchor, "Remove this addon?", "Remove",
            lambda: apply(lambda profile: profile.delete_addon(addon.url), None))))
        self.show_popover(anchor, body, toggle)

    def open_profiles(self) -> None:
        self.refresh_profiles(self.profiles)
        self.nav.push_by_tag("Profiles")

    def refresh_profiles(self, profiles: list[Profile]) -> None:
        self.profiles = profiles
        active_id = self.active_profile.profile_id if self.active_profile is not None else None
        if not any(profile.id == active_id for profile in profiles):
            active_id = profiles[0].id
            self.active_profile = self.database.for_profile(active_id)
            self.last_focus.clear()
        buttons = [self.button("Add profile", self.add_profile)]
        for profile in profiles:
            button = avatar(profile, active=profile.id == active_id)
            button.connect("clicked", self.profile_actions, profile)
            buttons.append(button)
        self.build_page("Profiles", buttons, grid=True)

    def show_popover(self, anchor: Gtk.Widget, content: Gtk.Widget, focus: Gtk.Widget) -> None:
        pop = Gtk.Popover(child=content)
        pop.set_parent(anchor)
        pop.connect("closed", lambda *_: (pop.unparent(), anchor.grab_focus()))
        pop.popup()
        focus.grab_focus()

    def close_popover(self) -> None:
        pop = next((p for p in iter_popovers(self) if p.get_visible()), None)
        if pop is not None:
            pop.popdown()

    def profile_actions(self, anchor: Gtk.Button, profile: Profile) -> None:
        if self.busy:
            return

        def switch_to_profile() -> None:
            self.close_popover()
            self.switch_profile(profile)

        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        switch = self.button("Switch to " + profile.name, switch_to_profile)
        body.append(switch)
        body.append(self.button("Rename", lambda: self.edit_profile(
            anchor, profile.name, lambda name: self.database.rename_profile(profile.id, name)
        )))
        if len(self.profiles) > 1:
            body.append(self.button("Delete", lambda: self.confirm(
                anchor, f"Delete {profile.name} and their data?", "Delete",
                lambda: self.change_profiles(lambda: self.database.delete_profile(profile.id))
            )))
        self.show_popover(anchor, body, switch)

    def add_profile(self) -> None:
        self.edit_profile(self.cards["Profiles"][0], "", self.database.add_profile)

    def edit_profile(self, anchor: Gtk.Widget, name: str,
                     change: Callable[[str], object]) -> None:
        if self.busy:
            return
        self.close_popover()
        body, focus = name_editor(name, lambda value: self.change_profiles(lambda: change(value)))
        self.show_popover(anchor, body, focus)

    def change_profiles(self, change: Callable[[], object]) -> None:
        def job() -> list[Profile]:
            change()
            return self.database.list_profiles()

        def done(profiles: list[Profile]) -> None:
            self.close_popover()
            self.refresh_profiles(profiles)

        self.run_db(job, done)

    def confirm(self, anchor: Gtk.Widget, message: str, label: str,
                action: Callable[[], None]) -> None:
        if self.busy:
            return
        self.close_popover()
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        body.append(Gtk.Label(label=message, wrap=True, max_width_chars=38))
        cancel = self.button("Cancel", self.close_popover)
        body.append(cancel)
        body.append(self.button(label, action))
        self.show_popover(anchor, body, cancel)

    def backup(self) -> None:
        self.confirm(self.cards["Settings"][1], "Save a backup of all profiles to the backup file?",
                     "Back up", self.save_backup)

    def save_backup(self) -> None:
        self.close_popover()
        self.run_db(self.database.backup, lambda _: self.toast.add_toast(Adw.Toast.new("Backup saved")))

    def confirm_restore(self) -> None:
        self.confirm(self.cards["Settings"][2], "Replace all current profiles and data with the backup?",
                     "Restore", self.restore_backup)

    def restore_backup(self) -> None:
        self.close_popover()
        self.run_db(self.database.restore, self.choose_initial_profile)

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
        if self.active_profile is None or self.busy:
            return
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
        if self.busy and result == Back.POP:
            return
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
        if self.busy:
            return True
        root = self.dialog or self
        focus = root.get_focus()
        pop = next((p for p in iter_popovers(self) if p.get_visible()), None)
        if action in DIRECTIONS:
            direction = DIRECTIONS[action]
            if pop is not None or self.dialog is not None:
                (pop or root).child_focus(GTK_DIRECTIONS[direction])
                return True
            section = self.section()
            cards = self.cards[section]
            if section in ("Profiles", "Choose a profile", "Loading") and focus not in self.sidebar:
                index = cards.index(focus) if focus in cards else 0
                if section == "Profiles" and direction == "left" and index % COLUMNS == 0:
                    self.sidebar[SECTIONS.index("Settings")].grab_focus()
                else:
                    cards[grid_index(index, direction, len(cards))].grab_focus()
                return True
            if section == "Addons" and focus not in self.sidebar:
                index = cards.index(focus) if focus in cards else 0
                if direction == "left":
                    self.sidebar[SECTIONS.index("Settings")].grab_focus()
                elif direction in ("up", "down"):
                    offset = -1 if direction == "up" else 1
                    cards[max(0, min(index + offset, len(cards) - 1))].grab_focus()
                return True
            zone = "sidebar" if focus in self.sidebar else "content"
            items = self.sidebar if zone == "sidebar" else cards
            index = items.index(focus) if focus in items else 0
            sidebar_section = section if section in SECTIONS else "Settings"
            zone, index = move_focus(zone, index, direction, len(cards),
                                     SECTIONS.index(sidebar_section))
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
        self.closed = True
        self.worker.shutdown(wait=False, cancel_futures=True)
        if self.addon_job is not None:
            self.addon_job.cancel()
        self.addon_worker.submit(self.addon_client.close)
        self.addon_worker.shutdown(wait=False)
        self.remote.close()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self.css)
        return False
