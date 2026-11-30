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
from ..trakt import CACHE, DISCOVER_CACHE, SYNC_INTERVAL, DeviceCode, Pending, TraktClient, TraktError
from .common import skeleton

if TYPE_CHECKING:
    from ..window import CinemaWindow

Result = TypeVar("Result")
log = logging.getLogger(__name__)


class TraktSettings:
    def __init__(self, window: CinemaWindow) -> None:
        self.window = window
        self.client = TraktClient()
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="trakt")
        self.timer = 0
        self.poll_timer = 0
        self.attempt = 0
        self.syncing: set[ProfileData] = set()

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
        if profile in self.syncing:
            if finished is not None:
                finished()
            return
        self.syncing.add(profile)

        def job() -> bool:
            try:
                return self.client.sync(profile)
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
        if not self.client.configured:
            return

        def scrobble() -> bool:
            try:
                self.client.scrobble(profile, event, item)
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
        if not self.client.configured:
            return

        def done(result: tuple[int, int]) -> None:
            sent, waiting = result
            if waiting:
                self.report(profile, "Trakt changes are waiting to be sent.")
            if sent:
                self.window.refresh_trakt()

        self.submit(profile, lambda: self.client.queue_history(profile, item, remove=not watched),
                    done, lambda error: self.report(profile, error))

    def open(self) -> None:
        self.load()
        self.window.nav.push_by_tag("Trakt")

    def load(self) -> None:
        profile = self.window.active_profile
        if profile is None:
            return
        if not self.client.configured:
            self.render("Trakt is not configured in this build")
            return
        self.render("Loading Trakt account…", loading=True)

        def ready(auth: TraktAuth | None) -> None:
            if auth is None:
                self.render("Sign in to sync with Trakt.",
                            [("Sign in", lambda: self.sign_in(profile))])
            else:
                self.render(f"Signed in as {auth.username}", [
                    ("Sign out", lambda: self.sign_out(profile)),
                    ("Sync now", lambda: self.sync(profile, show_status=True)),
                ])

        self.submit(profile, profile.get_trakt_auth, ready,
                    lambda error: self.render(error, [("Retry", self.load)]),
                    current=lambda: self.window.section() == "Trakt")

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
        self.cancel_sign_in()
        attempt = self.attempt

        def current() -> bool:
            return self.attempt == attempt and self.window.section() == "Trakt"

        def failed(error: str) -> None:
            self.render(error, [("Retry", lambda: self.sign_in(profile))])

        def prepare() -> tuple[DeviceCode, bytes | None]:
            device = self.client.device_code()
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
                    self.submit(profile, lambda: self.client.poll(device),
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
        def remove() -> None:
            from ..sync_queue import QUEUE_SETTING, STATUS_SETTING

            profile.clear_trakt((CACHE, DISCOVER_CACHE, QUEUE_SETTING, STATUS_SETTING))
            self.client.clear_custom_lists(profile)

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
        self.worker.submit(self.client.close)
        self.worker.shutdown(wait=False)
