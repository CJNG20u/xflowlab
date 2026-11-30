"""Remote-friendly music server settings. Network and database work stay off GTK."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

from ..db import ProfileData
from ..subsonic import SETTING, MusicError, MusicServer, ServerInfo, SubsonicClient, server_url
from ..views.profiles import name_editor
from ..views.settings_hub import SettingGroup, SettingRow
from ..views.tv import action_row, dialog_button


def check_music_server(config: MusicServer) -> ServerInfo:
    with SubsonicClient(config) as client:
        return client.ping()


class MusicController:
    def music_group(self) -> SettingGroup:
        if self.profile_lock.kids:
            return SettingGroup("Music server", [])
        config = self.music_config
        rows = [SettingRow("Music server", "Optional Subsonic or OpenSubsonic server",
                           ("Connected" if self.music_info else "Saved") + f" · {config.host}"
                           if config.server else "Not connected",
                           icon="folder-music-symbolic", action=self.edit_music_server)]
        if config.server:
            rows.extend([
                SettingRow("Test music connection", "", action=lambda button:
                           self.review_music_server(button, config, saved=True)),
                SettingRow("Disconnect music server", "", action=self.disconnect_music),
            ])
        return SettingGroup("Music server", rows)

    def edit_music_server(self, anchor: Gtk.Button) -> None:
        def edit(title: str, save: Callable[[str], None], *, masked: bool = False,
                 symbols: str = "") -> None:
            body, first = name_editor("", save, placeholder=title, max_length=512,
                                      symbols=symbols, masked=masked)
            self.show_popover(anchor, body, first, title=title)

        def server_entered(value: str) -> None:
            try:
                url = server_url(value)
            except MusicError as error:
                self.notify(str(error))
                return

            def ready(user: str = "", password: str = "", key: str = "") -> None:
                try:
                    config = MusicServer.from_input(url, user, password, key, allow_http=True)
                except MusicError as error:
                    self.notify(str(error))
                    return
                self.review_music_server(anchor, config)

            def password() -> None:
                edit("Music server username", lambda user: edit(
                    "Music server password", lambda pwd: ready(user, pwd),
                    masked=True, symbols="-_.@!#$%&*+=?/:^"))

            def api_key() -> None:
                edit("Music server API key", lambda key: ready(key=key),
                     masked=True, symbols="-_.=")

            cancel = dialog_button("Cancel", self.close_popover)
            self.show_popover(anchor, action_row([
                cancel, dialog_button("Username and password", password),
                dialog_button("API key", api_key)]), cancel, title="Music server credentials")

        edit("Music server URL", server_entered, symbols=":/.-_[]~%")

    def review_music_server(self, anchor: Gtk.Button, config: MusicServer, *,
                            saved: bool = False) -> None:
        profile = self.active_profile
        if profile is None or self.profile_lock.kids:
            return
        message = config.host
        if config.allow_http:
            message += "\nHTTP sends authentication data unencrypted. Continue on a trusted network."
        cancel = dialog_button("Cancel", self.close_popover)
        test = dialog_button("Test connection", lambda: check(False))
        connect = dialog_button("Connect", lambda: check(True))
        controls = [cancel, test] if saved else [cancel, test, connect]
        self.show_popover(anchor, action_row(controls), cancel, title="Music server", message=message)
        prompt = self.popover

        def current() -> bool:
            return self.popover is prompt and not self.profile_lock.kids

        def check(save: bool) -> None:
            test.set_sensitive(False)
            connect.set_sensitive(False)
            self.notify("Checking the music server…")

            def checked(info: ServerInfo) -> None:
                test.set_sensitive(True)
                connect.set_sensitive(True)
                if save:
                    self.store_music_server(profile, config, info)
                else:
                    if saved:
                        self.music_info = info
                        self.render_settings()
                    self.notify("The music server accepted the credentials.")

            def failed(error: str) -> None:
                test.set_sensitive(True)
                connect.set_sensitive(True)
                if saved:
                    self.music_info = None
                    self.render_settings()
                self.notify(error)

            def job() -> tuple[ServerInfo | None, str]:
                try:
                    return check_music_server(config), ""
                except MusicError as error:
                    return None, str(error)

            def done(result: tuple[ServerInfo | None, str]) -> None:
                info, error = result
                if info is None:
                    failed(error)
                else:
                    checked(info)

            self.submit_browse(profile, current, job, done, failed)

    def apply_music_config(self, config: MusicServer, info: ServerInfo | None) -> None:
        self.music_config, self.music_info = config, info

    def store_music_server(self, profile: ProfileData, config: MusicServer,
                           info: ServerInfo | None) -> None:
        self.close_popover()

        def saved(_: None) -> None:
            if self.active_profile is profile:
                self.apply_music_config(config, info)
                self.render_settings()
                self.notify("Music server connected." if config.server else "Music server disconnected.")

        self.run_db(lambda: profile.set_setting(SETTING, config.dump() if config.server else None),
                    saved)

    def disconnect_music(self, anchor: Gtk.Button) -> None:
        profile = self.active_profile
        if profile is not None:
            self.confirm(anchor, "Disconnect the music server?", "Disconnect",
                         lambda: self.store_music_server(profile, MusicServer(), None),
                         detail="This removes this profile's saved music credentials.")
