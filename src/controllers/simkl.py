"""Simkl in Settings → Tracking: client ID, device sign-in, sync and watched marks."""
from __future__ import annotations

import logging
from concurrent.futures import Future
from time import monotonic

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

from ..db import ProfileData, Progress  # noqa: E402
from ..simkl import SETTING, Account, Device, SimklError, valid_client_id  # noqa: E402
from ..views.profiles import name_editor  # noqa: E402
from ..views.settings_hub import SettingGroup, SettingRow  # noqa: E402
from ..views.tv import action_row, dialog_button, qr_png, qr_picture  # noqa: E402

log = logging.getLogger("src.window")
SYNC_SECONDS = 30 * 60  # /sync/activities first, so a quiet account costs one small request


class SimklController:
    """Mixed into CinemaWindow (uses simkl, browse_worker, popovers, settings values)."""

    def simkl_group(self, values: dict[str, object]) -> SettingGroup:
        account = values.get("simkl")
        account = account if isinstance(account, Account) else Account()
        rows = [SettingRow("Simkl client ID",
                           "Free: create an app at simkl.com → Settings → Developer "
                           "(type TV, devices & command line). Easier from your phone.",
                           account.masked, icon="dialog-password-symbolic",
                           action=self.edit_simkl_id, chevron=True)]
        if account.client_id:
            rows.append(SettingRow("Simkl account", "Sync watched movies and episodes",
                                   "Signed in" if account.signed_in else "Not signed in",
                                   icon="avatar-default-symbolic",
                                   action=self.simkl_account, chevron=True))
        if account.signed_in:
            rows.append(SettingRow("Sync Simkl now", "Fetch your Simkl history",
                                   icon="view-refresh-symbolic",
                                   action=lambda _: self.simkl_sync(self.active_profile,
                                                                    announce=True)))
        return SettingGroup("Simkl", rows)

    def save_simkl(self, account: Account, note: str) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def job() -> None:
            profile.set_setting(SETTING, account.dump())

        def done(_: None) -> None:
            self.notify(note)
            self.load_settings_values()
            self.simkl_start(profile)
            self.refresh_trakt()

        self.run_db(job, done)

    def edit_simkl_id(self, anchor: Gtk.Widget) -> None:
        current = self.settings_values.get("simkl")
        current = current if isinstance(current, Account) else Account()

        def save(text: str) -> None:
            text = text.strip()
            if not valid_client_id(text):
                self.notify("That doesn't look like a Simkl client ID.")
                return
            self.close_popover()
            same = text == current.client_id
            self.save_simkl(current if same else Account(text), "Simkl client ID saved.")

        body, focus = name_editor("", save, placeholder="Client ID", symbols="-_",
                                  max_length=128)
        self.show_popover(anchor, body, focus, title="Simkl client ID",
                          message="Set up from phone is easier for long IDs.")

    def simkl_account(self, anchor: Gtk.Widget) -> None:
        account = self.settings_values.get("simkl")
        if not isinstance(account, Account) or not account.client_id:
            return
        if not account.signed_in:
            self.simkl_sign_in(anchor, account.client_id)
            return
        cancel = dialog_button("Cancel", self.close_popover)
        out = dialog_button("Sign out", lambda: (
            self.close_popover(),
            self.save_simkl(Account(account.client_id), "Signed out of Simkl.")), destructive=True)
        self.show_popover(anchor, action_row([cancel, out]), cancel, title="Simkl",
                          message="Signing out removes Simkl history from this profile's "
                                  "screens. Nothing is deleted on Simkl.")

    def simkl_sign_in(self, anchor: Gtk.Widget, client_id: str) -> None:
        profile = self.active_profile
        if profile is None:
            return
        client = self.simkl

        def prepare() -> tuple[Device, bytes | None]:
            device = client.device_code(client_id)
            return device, qr_png(device.qr_url)

        def prepared(future: Future) -> bool:
            error = future.exception()
            if error is not None:
                self.notify(str(error) if isinstance(error, SimklError)
                            else "Couldn't start Simkl sign-in.")
                return GLib.SOURCE_REMOVE
            device, png = future.result()
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
            if png:
                body.append(qr_picture(png))
            cancel = dialog_button("Cancel", self.close_popover)
            body.append(action_row([cancel]))
            self.show_popover(anchor, body, cancel, title="Sign in to Simkl",
                              message=f"Scan the code, or open {device.url} and enter "
                                      f"{device.user_code}")
            dialog = self.popover
            schedule(device, dialog, device.interval)
            return GLib.SOURCE_REMOVE

        def schedule(device: Device, dialog: object, delay: float) -> None:
            if monotonic() + delay > device.deadline:
                if self.popover is dialog:
                    self.close_popover()
                self.notify("The Simkl code expired. Try again.")
                return

            def poll() -> bool:
                if self.popover is not dialog or self.active_profile is not profile:
                    return GLib.SOURCE_REMOVE  # dialog closed: stop asking
                self.browse_worker.submit(client.poll, client_id, device).add_done_callback(
                    lambda future: GLib.idle_add(polled, future, device, dialog))
                return GLib.SOURCE_REMOVE

            GLib.timeout_add(int(delay * 1000), poll)

        def polled(future: Future, device: Device, dialog: object) -> bool:
            if self.popover is not dialog:
                return GLib.SOURCE_REMOVE
            error = future.exception()
            if error is not None:
                self.close_popover()
                self.notify(str(error) if isinstance(error, SimklError)
                            else "Simkl sign-in failed.")
                return GLib.SOURCE_REMOVE
            result = future.result()
            if isinstance(result, Account):
                self.close_popover()
                self.save_simkl(result, "Signed in to Simkl.")
            else:
                schedule(device, dialog, float(result))
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(prepare).add_done_callback(
            lambda future: GLib.idle_add(prepared, future))

    def simkl_start(self, profile: ProfileData | None) -> None:
        """Sync now and every half hour while this profile is active."""
        if self.simkl_timer:
            GLib.source_remove(self.simkl_timer)
            self.simkl_timer = 0
        if profile is None:
            return

        def tick() -> bool:
            if self.active_profile is not profile:
                self.simkl_timer = 0
                return GLib.SOURCE_REMOVE
            self.simkl_sync(profile)
            return GLib.SOURCE_CONTINUE

        tick()
        self.simkl_timer = GLib.timeout_add_seconds(SYNC_SECONDS, tick)

    def simkl_sync(self, profile: ProfileData | None, *, announce: bool = False) -> None:
        if profile is None:
            return
        client = self.simkl

        def finished(future: Future) -> bool:
            if self.closed or self.active_profile is not profile:
                return GLib.SOURCE_REMOVE
            error = future.exception()
            if error is not None:
                log.info("Simkl sync failed (%s)", error if isinstance(error, SimklError)
                         else type(error).__name__)
                if announce:
                    self.notify(str(error) if isinstance(error, SimklError)
                                else "Simkl sync failed.")
                return GLib.SOURCE_REMOVE
            if future.result():
                self.refresh_trakt()
            if announce:
                self.notify("Simkl is up to date.")
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(client.sync, profile).add_done_callback(
            lambda future: GLib.idle_add(finished, future))

    def simkl_mark(self, profile: ProfileData, item: Progress) -> None:
        """Add a finished movie/episode to Simkl history (no-op when not signed in)."""
        if not item.watched:
            return
        client = self.simkl

        def job() -> None:
            try:
                client.push_watched(profile, item)
            except SimklError as error:
                log.info("Simkl history update failed (%s)", error)

        self.browse_worker.submit(job)
