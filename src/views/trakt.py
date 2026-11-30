"""Trakt Settings page and background synchronization."""
from __future__ import annotations

import logging
import subprocess
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from time import monotonic
from typing import TYPE_CHECKING, TypeVar

from gi.repository import Adw, Gdk, GLib, Gtk

from ..db import ProfileData, Progress, TraktAuth
from .. import sync_queue
from ..trakt import (
    CACHE, DISCOVER_CACHE, SYNC_INTERVAL, DeviceCode, Pending, TraktClient, TraktCredentials,
    TraktError,
)
from .common import skeleton
from .tv import action_row, dialog_button
from .profiles import name_editor

if TYPE_CHECKING:
    from ..window import CinemaWindow

Result = TypeVar("Result")
log = logging.getLogger(__name__)


class TraktSettings:
    def __init__(self, window: CinemaWindow) -> None:
        self.window = window
        self.client = TraktClient()
        self.clients: dict[int, TraktClient] = {}
        self.retired: list[TraktClient] = [self.client]
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trakt")
        self.timer = 0
        self.poll_timer = 0
        self.attempt = 0
        self.syncing: set[ProfileData] = set()

    def set_credentials(self, profile: ProfileData, creds: TraktCredentials) -> None:
        client = self.clients.get(profile.profile_id)
        if client is not None and (client.client_id, client.secret) == (creds.client_id, creds.secret):
            self.client = client
            return
        if client is not None:
            self.retired.append(client)
        self.client = self.clients[profile.profile_id] = TraktClient(creds.client_id, creds.secret)

    def submit(self, profile: ProfileData, job: Callable[[], Result],
               done: Callable[[Result], None], failed: Callable[[str], None],
               *, current: Callable[[], bool] = lambda: True) -> None:
        def finish(future: Future[Result]) -> bool:
            window = self.window
            if window.closed or window.active_profile is not profile or not current():
                return GLib.SOURCE_REMOVE
            try:
                result = future.result()
            except TraktError as error:
                failed(str(error))
            except Exception:
                log.exception("Trakt operation failed")
                failed("Could not complete the Trakt request.")
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        future = self.worker.submit(job)
        future.add_done_callback(lambda completed: GLib.idle_add(finish, completed))

    def start(self, profile: ProfileData | None) -> None:
        self.cancel_sign_in()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if profile is None or not self.client.configured:
            return

        def tick() -> bool:
            if self.window.active_profile is profile:
                self.sync(profile)
            return GLib.SOURCE_CONTINUE

        tick()
        self.timer = GLib.timeout_add_seconds(SYNC_INTERVAL, tick)

    def record(self, profile: ProfileData, error: str = "") -> None:
        """Remember when sync last worked, or why it didn't (Settings → Tracking)."""
        from datetime import datetime

        from ..sync_queue import STATUS_SETTING

        def store() -> None:
            stored = profile.get_setting(STATUS_SETTING)
            status = dict(stored) if isinstance(stored, dict) else {}
            if error:
                status["error"] = error
            else:
                status = {"last_ok": datetime.now().isoformat(timespec="minutes")}
            profile.set_setting(STATUS_SETTING, status)

        self.worker.submit(store)

    def sync(self, profile: ProfileData, *, show_status: bool = False,
             finished: Callable[[], None] | None = None) -> None:
        client = self.client
        if profile in self.syncing:
            if finished is not None:
                finished()
            return
        self.syncing.add(profile)

        def job() -> bool:
            try:
                return client.sync(profile)
            finally:
                GLib.idle_add(self.syncing.discard, profile)

        def done(changed: bool) -> None:
            self.record(profile)
            if finished is not None:
                finished()
            if self.window.home is not None:
                self.window.home.set_watchlist_status("")
            if changed:
                self.window.refresh_trakt()
            if show_status and self.window.section() == "Trakt":
                self.load()

        def failed(error: str) -> None:
            self.record(profile, error)
            if finished is not None:
                finished()
            if self.window.home is not None:
                self.window.home.set_watchlist_status(
                    error, lambda: self.sync(profile))
            if show_status and self.window.section() == "Trakt":
                self.render(error, [("Retry", lambda: self.sync(profile, show_status=True)),
                                    ("Account", self.load)])
            else:
                self.report(profile, error, lambda: self.sync(profile))

        if self.window.home is not None:
            self.window.home.set_watchlist_status("Syncing Trakt…")
        if show_status:
            self.render("Syncing Trakt…", loading=True)
        self.submit(profile, job, done, failed)

    def report(self, profile: ProfileData, error: str,
               retry: Callable[[], None] | None = None) -> None:
        toast = Adw.Toast.new(error)
        if retry is not None:
            toast.set_button_label("Retry")
            toast.connect("button-clicked", lambda *_: retry()
                          if self.window.active_profile is profile else None)
        self.window.toast.add_toast(toast)

    def event(self, profile: ProfileData, event: str, item: Progress) -> None:
        client = self.client
        if not client.configured:
            return

        def scrobble() -> bool:
            try:
                client.scrobble(profile, event, item)
            except TraktError:
                if event != "stop" or not item.watched or profile.get_trakt_auth() is None:
                    raise
                queue = profile.get_setting(sync_queue.QUEUE_SETTING)
                profile.set_setting(sync_queue.QUEUE_SETTING, sync_queue.add(queue, "watched", item))
                return True
            return False

        def done(queued: bool) -> None:
            if queued:
                self.report(profile, "Trakt changes are waiting to be sent.")

        self.submit(profile, scrobble, done, lambda error: self.report(profile, error))

    def mark(self, profile: ProfileData, item: Progress, *, watched: bool = True) -> None:
        """Send a watched (or unwatched) mark; if Trakt can't be reached it waits in a queue."""
        client = self.client
        if not client.configured:
            return

        def done(result: tuple[int, int]) -> None:
            sent, waiting = result
            if waiting:
                self.report(profile, "Trakt changes are waiting to be sent.")
            if sent:
                self.window.refresh_trakt()

        self.submit(profile, lambda: client.queue_history(profile, item, remove=not watched),
                    done, lambda error: self.report(profile, error))

    def watchlist_menu(self, profile: ProfileData, anchor: Gtk.Button, meta: dict) -> None:
        window = self.window
        client = self.client
        view = window.details

        def current() -> bool:
            return window.details is view and window.section() == "Details" and self.client is client

        def ready(member: bool) -> None:
            def apply() -> None:
                window.close_popover()
                anchor.set_sensitive(False)

                def finished(error: str = "") -> None:
                    anchor.set_sensitive(True)
                    if error:
                        window.notify(error)
                    else:
                        window.notify("Removed from Trakt watchlist." if member
                                      else "Added to Trakt watchlist.")
                        window.refresh_trakt()

                self.submit(profile, lambda: client.change_watchlist(profile, meta, add=not member),
                            lambda _: finished(), finished,
                            current=lambda: self.client is client)

            cancel = dialog_button("Cancel", window.close_popover)
            change = dialog_button("Remove" if member else "Add", apply, destructive=member)
            window.show_popover(anchor, action_row([cancel, change]), cancel,
                               title="Trakt watchlist")

        self.submit(profile, lambda: client.on_watchlist(profile, meta["type"], meta["id"]),
                    ready, window.notify, current=current)

    def open(self) -> None:
        self.load()
        self.window.nav.push_by_tag("Trakt")

    def load(self) -> None:
        profile = self.window.active_profile
        if profile is None:
            return
        if not self.client.configured:
            self.render("Create your own application at trakt.tv/oauth/applications.",
                        [("Enter API credentials", lambda: self.edit_credentials(profile))])
            return
        self.render("Loading Trakt account…", loading=True)

        def ready(auth: TraktAuth | None) -> None:
            account = ([("Disconnect", lambda: self.sign_out(profile)),
                        ("Sync now", lambda: self.sync(profile, show_status=True))]
                       if auth else [("Connect account", lambda: self.sign_in(profile))])
            self.render(f"Connected as {auth.username}" if auth else "Application ID ends in "
                        + self.client.client_id[-4:] + ". Connect to sync watch history.",
                        [*account, ("Test application ID", lambda: self.test_credentials(profile)),
                         ("Replace credentials", lambda: self.edit_credentials(profile)),
                         ("Remove credentials", lambda: self.remove_credentials(profile))])

        self.submit(profile, profile.get_trakt_auth, ready,
                    lambda error: self.render(error, [("Retry", self.load)]),
                    current=lambda: self.window.section() == "Trakt")

    def edit_credentials(self, profile: ProfileData) -> None:
        window = self.window

        def edit(heading: str, save: Callable[[str], None]) -> None:
            anchor = window.page_focus() or window.rail_button("Home")
            body, focus = name_editor("", save, placeholder=heading, symbols="-_",
                                      max_length=128, masked=True)
            window.show_popover(anchor, body, focus, title=heading,
                                message="Create an app at trakt.tv/oauth/applications. "
                                        "You can also enter the values from your phone.")

        def enter_secret(client_id: str) -> None:
            def save(secret: str) -> None:
                creds = TraktCredentials.load({"client_id": client_id.strip(),
                                               "secret": secret.strip()})
                if not creds.client_id:
                    window.notify("Enter the Client ID and Client Secret from your Trakt app.")
                    return
                window.close_popover()
                self.save_credentials(profile, creds)

            edit("Trakt Client Secret", save)

        edit("Trakt Client ID", enter_secret)

    def remove_credentials(self, profile: ProfileData) -> None:
        window = self.window
        anchor = window.page_focus() or window.rail_button("Home")
        window.confirm(anchor, "Remove Trakt credentials?", "Remove",
                       lambda: (window.close_popover(),
                                self.save_credentials(profile, TraktCredentials())),
                       detail="This disconnects Trakt on this profile.")

    def activate_credentials(self, profile: ProfileData, creds: TraktCredentials) -> None:
        self.set_credentials(profile, creds)
        self.start(profile)
        self.window.home_dirty = True
        if self.window.home is not None:
            self.window.home.clear_private_trakt_rows()

    def save_credentials(self, profile: ProfileData, creds: TraktCredentials) -> None:
        self.cancel_sign_in()

        def done(_: None) -> None:
            self.activate_credentials(profile, creds)
            self.window.load_settings_values()
            if self.window.section() == "Trakt":
                self.load()

        self.submit(profile, lambda: creds.save(profile), done, self.window.notify)

    def test_credentials(self, profile: ProfileData) -> None:
        client = self.client
        self.render("Checking the Trakt application ID…", loading=True)
        self.submit(profile, client.test_connection,
                    lambda _: self.render("Trakt accepted the application ID. "
                                          "Connect the account to verify the secret.",
                                          [("Account", self.load)]),
                    lambda error: self.render(error, [("Retry", lambda: self.test_credentials(
                        profile)), ("Account", self.load)]),
                    current=lambda: self.window.section() == "Trakt" and self.client is client)

    def render(self, note: str, actions: list[tuple[str, Callable[[], None]]] | None = None,
               qr: bytes | None = None, *, loading: bool = False) -> None:
        window = self.window
        buttons = [window.button(label, callback) for label, callback in (actions or [])]
        buttons.append(window.button("Back", window.handle_back))
        window.build_page("Trakt", buttons, note=note)
        if loading:
            window.pages["Trakt"].get_child().append(skeleton())
        if qr is not None:
            texture = Gdk.Texture.new_from_bytes(GLib.Bytes.new(qr))
            picture = Gtk.Picture(paintable=texture, can_shrink=False, halign=Gtk.Align.START)
            window.pages["Trakt"].get_child().append(picture)

    def sign_in(self, profile: ProfileData) -> None:
        client = self.client
        self.cancel_sign_in()
        attempt = self.attempt

        def current() -> bool:
            return self.attempt == attempt and self.window.section() == "Trakt"

        def failed(error: str) -> None:
            self.render(error, [("Retry", lambda: self.sign_in(profile))])

        def prepare() -> tuple[DeviceCode, bytes | None]:
            device = client.device_code()
            try:
                qr = subprocess.run(["qrencode", "-o", "-", "-s", "7", "--", device.qr_url],
                                    check=True, capture_output=True, timeout=5).stdout
            except (OSError, subprocess.SubprocessError):
                log.warning("Could not generate the Trakt sign-in QR code")
                qr = None
            return device, qr

        def schedule(device: DeviceCode) -> None:
            def poll() -> bool:
                self.poll_timer = 0
                if current():
                    self.submit(profile, lambda: client.poll(device),
                                lambda result: polled(device, result), failed, current=current)
                return GLib.SOURCE_REMOVE

            remaining = device.deadline - monotonic()
            if remaining <= 0:
                failed("The Trakt code expired.")
            else:
                self.poll_timer = GLib.timeout_add(
                    max(1, int(1000 * min(remaining + .01, device.interval))), poll)

        def polled(device: DeviceCode, result: TraktAuth | Pending) -> None:
            if isinstance(result, Pending):
                schedule(replace(device, interval=result.interval))
                return
            self.submit(profile, lambda: profile.set_trakt_auth(result), signed_in, failed,
                        current=current)

        def signed_in(_: None) -> None:
            self.window.home_dirty = True
            self.load()
            self.sync(profile)

        def prepared(result: tuple[DeviceCode, bytes | None]) -> None:
            device, qr = result
            self.render(f"Visit {device.url} and enter {device.user_code}\n"
                        "Waiting for Trakt approval…", qr=qr)
            schedule(device)

        self.render("Getting a Trakt sign-in code…", loading=True)
        self.submit(profile, prepare, prepared, failed, current=current)

    def cancel_sign_in(self) -> None:
        self.attempt += 1
        if self.poll_timer:
            GLib.source_remove(self.poll_timer)
            self.poll_timer = 0

    def sign_out(self, profile: ProfileData) -> None:
        client = self.client
        def remove() -> None:
            from ..sync_queue import QUEUE_SETTING, STATUS_SETTING

            profile.clear_trakt((CACHE, DISCOVER_CACHE, QUEUE_SETTING, STATUS_SETTING))
            client.clear_custom_lists(profile)

        def done(_: None) -> None:
            self.window.home_dirty = True
            if self.window.home is not None:
                self.window.home.clear_private_trakt_rows()
                self.window.home.set_watchlist_status("")
            self.window.refresh_trakt()
            if self.window.section() == "Trakt":
                self.load()

        def failed(error: str) -> None:
            if self.window.section() == "Trakt":
                self.render(error, [("Retry", lambda: self.sign_out(profile)), ("Account", self.load)])
            else:
                self.report(profile, error)

        self.render("Signing out of Trakt…", loading=True)
        self.submit(profile, remove, done, failed)

    def close(self) -> None:
        self.cancel_sign_in()
        if self.timer:
            GLib.source_remove(self.timer)
        self.worker.shutdown(wait=False)

    def finish_close(self) -> None:
        self.worker.shutdown(wait=True)
        for client in (*self.clients.values(), *self.retired):
            client.close()
