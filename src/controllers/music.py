"""Remote-friendly music server settings. Network and database work stay off GTK."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from gi.repository import Adw, Gtk

from ..db import ProfileData
from ..music_actions import HISTORY, MusicAccess
from ..music_queue import MusicQueue
from .music_playback import BITRATES, QUALITY
from ..music_library import PAGE_SIZE, MusicItem, collection, details, group, items, search
from ..playback_logic import format_time
from ..subsonic import SETTING, MusicError, MusicServer, ServerInfo, SubsonicClient, server_url
from ..views.common import label
from ..views.music import MusicView
from ..views.profiles import name_editor
from ..views.settings_hub import SettingGroup, SettingRow
from ..views.tv import action_row, dialog_button, menu_list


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
                SettingRow("Music quality", "Optional server-side maximum bitrate",
                           f"{self.music_bitrate} kbps" if self.music_bitrate else "Original",
                           action=lambda _: self.cycle_music_quality()),
                SettingRow("Music listening history", "Report completed listens to this music server",
                           switch=self.music_history, action=lambda _: self.toggle_music_history()),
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
        old = getattr(self, "music_config", None)
        if old is not None and old != config:
            self.stop_music()
            self.music_queue = MusicQueue()
        self.music_config, self.music_info = config, info
        profile = getattr(self, "active_profile", None)
        profile_id = profile.profile_id if profile is not None else None
        old_scope = self.music_proxy.profile
        self.music_proxy.configure(profile_id, config)
        if old != config or old_scope != profile_id:
            self.music_home = None
            self.music_access = MusicAccess()
            if hasattr(self, "nav") and self.section() == "Music":
                self.prepare_music_home()
                self.restore_focus()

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

    def music_available(self) -> bool:
        return bool(self.active_profile is not None and self.appearance.show_music
                    and not self.profile_lock.kids)

    def update_music_rail(self) -> None:
        available = self.music_available()
        if self.profile_lock.kids:
            self.stop_music()
        self.rail.buttons["Music"].set_visible(available)
        if not available and (self.section() == "Music" or self.section().startswith("Music · ")):
            self.open_section("Home")

    def new_music_view(self, heading: str, tag: str, kind=MusicView) -> MusicView:
        profile, config = self.active_profile, self.music_config

        def submit(job: Callable, done: Callable, failed: Callable) -> None:
            if profile is None:
                return

            def load():
                try:
                    return job(), ""
                except MusicError as error:
                    return None, str(error)

            def result(answer):
                items, error = answer
                if error:
                    failed(error)
                else:
                    done(items)

            def current() -> bool:
                if self.music_config != config or self.profile_lock.kids:
                    return False
                if tag == "Music":
                    return self.music_home is view
                stack = self.nav.get_navigation_stack()
                return any(stack.get_item(index).get_tag() == tag
                           for index in range(stack.get_n_items()))

            self.submit_browse(profile, current, load, result, failed)

        def artwork(cover: str) -> str:
            return self.music_proxy.url(self.local.base() if self.local else "", "getCoverArt", cover)

        view = kind(heading, self.images, submit, artwork, self.open_music_item,
                    lambda: self.content_ready(tag))
        view.current_song = lambda: self.music_queue.current.id if (
            self.music_active and self.music_queue.current is not None) else ""
        return view

    def prepare_music_home(self) -> None:
        if self.music_home is not None:
            return
        view = self.music_home = self.new_music_view("Music", "Music")
        self.pages["Music"].set_child(view)
        if not self.music_config.server:
            view.info("Connect a Subsonic or OpenSubsonic server to browse your music.")
            view.buttons([("Connect Music Server", self.edit_music_server),
                          ("Set up from phone", self.start_phone_setup)])
            return
        config = self.music_config
        self.load_music_access(view)
        view.buttons([(name, lambda _button, name=name: self.open_music_catalog(name))
                      for name in ("Artists", "Albums", "Songs", "Genres", "Playlists",
                                   "Favorites")] + [("Search…", self.music_search),
                                                    ("Queue", lambda _: self.open_music_queue())])
        for name in ("Recently added", "Recently played", "Frequently played", "Random albums",
                     "Favorites", "Playlists"):
            def fetch(offset: int, name: str = name) -> list[MusicItem]:
                with SubsonicClient(config) as client:
                    return collection(client, name, offset)

            view.add_row(name, fetch, lazy=True, paged=name != "Random albums")

    def push_music_page(self, heading: str, kind=MusicView) -> MusicView:
        if focus := self.page_focus():
            self.last_focus[self.section()] = focus
        self.music_page_number += 1
        tag = f"Music · {self.music_page_number}"
        view = self.new_music_view(heading, tag, kind)
        page = Adw.NavigationPage.new(view, heading)
        page.set_tag(tag)
        self.nav.push(page)
        return view

    def open_music_catalog(self, name: str, query: str = "") -> None:
        if not self.music_available() or not self.music_config.server:
            return
        config = self.music_config
        view = self.push_music_page(query if name == "Search" else name)
        if name == "Search":
            view.buttons([("Search…", self.music_search)])
        elif name == "Playlists":
            def ready(rights: MusicAccess) -> None:
                if rights.playlists:
                    view.buttons([("New playlist", lambda button:
                                   self.name_music_playlist(view, button))])
                    view.focus_ready()

            self.load_music_access(view, ready)

        def fetch(offset: int) -> list[MusicItem]:
            with SubsonicClient(config) as client:
                return search(client, query, offset) if name == "Search" else collection(
                    client, name, offset)

        view.add_row("Results" if name == "Search" else name, fetch)

    def music_search(self, anchor: Gtk.Button) -> None:
        def submitted(query: str) -> None:
            self.close_popover()
            if query.strip():
                self.open_music_catalog("Search", query.strip())

        body, focus = name_editor("", submitted, placeholder="Artist, album or song",
                                  max_length=120)
        self.show_popover(anchor, body, focus, title="Search music")

    def open_music_item(self, item: MusicItem) -> None:
        if not self.music_available() or not self.music_config.server:
            return
        config = self.music_config
        view = self.push_music_page(item.title)
        if item.kind == "song":
            note = " · ".join(filter(None, (item.artist, item.album,
                                            format_time(item.duration) if item.duration else "")))
            if note:
                view.info(note)
            view.buttons([("Play", lambda _: self.play_music_items([item])),
                          ("Play next", lambda _: self.append_music(item, next_=True)),
                          ("Add to queue", lambda _: self.append_music(item))])
            self.music_related(view, item)
            self.music_favorite_button(view, item)
            if self.music_access.playlists:
                view.buttons([("Add to playlist…", lambda button:
                               self.choose_music_playlist(view, button, item))])
            return

        def fetch() -> tuple[MusicItem, list[MusicItem], str]:
            with SubsonicClient(config) as client:
                return details(client, item)

        def begin() -> None:
            status.set_label("Loading…")
            retry.set_visible(False)
            view.submit(fetch, done, failed)

        def done(result: tuple[MusicItem, list[MusicItem], str]) -> None:
            media, entries, biography = result
            status.set_visible(False)
            if media.artwork:
                view.cover(media.artwork)
            note = " · ".join(filter(None, (media.artist, str(media.year) if media.year else "",
                                            media.genre, format_time(media.duration)
                                            if media.duration else "",
                                            f"{media.songs} tracks" if media.songs else "")))
            if note:
                view.info(note)
            if biography:
                view.info(biography)
            songs = [entry for entry in entries if entry.kind == "song"]
            if songs:
                view.buttons([("Play", lambda _: self.play_music_items(songs)),
                              ("Shuffle", lambda _: self.play_music_items(songs, shuffled=True))])
            elif media.kind == "artist" and entries:
                view.buttons([("Play", lambda _: play_discography(entries, False)),
                              ("Shuffle", lambda _: play_discography(entries, True))])
            if media.kind in ("album", "artist"):
                self.music_favorite_button(view, media)
            if media.kind == "playlist":
                view.playlist = media
                self.playlist_controls(view, media)
            if media.kind == "genre":
                def tracks(offset: int) -> list[MusicItem]:
                    if not offset:
                        return entries
                    with SubsonicClient(config) as client:
                        return details(client, media, offset)[1]
            else:
                def tracks(offset: int) -> list[MusicItem]:
                    return entries[offset:offset + PAGE_SIZE]

            view.add_row("Discography" if media.kind == "artist" else "Tracks", tracks,
                         duplicates=media.kind == "playlist")
            if media.kind == "artist":
                def popular() -> list[MusicItem]:
                    with SubsonicClient(config) as client:
                        response = client.call("getTopSongs", {"artist": media.title, "count": PAGE_SIZE},
                                               retry=False)
                    return items("song", group(response, "topSongs").get("song"))

                def show_popular(songs: list[MusicItem]) -> None:
                    if songs:
                        view.add_row("Popular songs", lambda _: songs, paged=False)

                view.submit(popular, show_popular, lambda _: None)

        def play_discography(albums: list[MusicItem], shuffled: bool) -> None:
            def load() -> list[MusicItem]:
                with SubsonicClient(config) as client:
                    songs = []
                    for album in albums:
                        songs.extend(details(client, album)[1])
                        if len(songs) >= 500:
                            break
                    return songs

            self.notify("Loading the discography…")
            view.submit(load, lambda songs: self.play_music_items(songs, shuffled=shuffled),
                        self.notify)

        def failed(error: str) -> None:
            status.set_label(error)
            retry.set_visible(True)
            view.focus_ready()

        status = label("Loading…")
        view.content.append(status)
        view.buttons([("Retry", lambda _: begin())])
        retry = view.control_rows[-1][0]
        begin()

    def music_favorite_button(self, view: MusicView, item: MusicItem) -> None:
        current = item

        def toggle(button: Gtk.Button) -> None:
            def done(enabled: bool) -> None:
                nonlocal current
                current = replace(current, starred=enabled)
                button.set_label("Unfavorite" if enabled else "Favorite")

            self.change_music_favorite(view, current, done)

        view.buttons([("Unfavorite" if current.starred else "Favorite", toggle)])

    def music_related(self, view: MusicView, item: MusicItem) -> None:
        actions = self.music_related_actions(item)
        if actions:
            view.buttons([(name, lambda _button, callback=callback: callback())
                          for name, callback in actions])

    def music_related_actions(self, item: MusicItem) -> list[tuple[str, Callable[[], None]]]:
        return [(f"Open {kind}", lambda kind=kind, id_=id_, title=title:
                 self.open_music_item(MusicItem(kind, id_, title)))
                for kind, id_, title in (("album", item.album_id, item.album),
                                         ("artist", item.artist_id, item.artist))
                if id_ and title]

    def music_context(self, anchor: Gtk.Widget | None) -> None:
        child = self.nav.get_visible_page().get_child()
        if not isinstance(child, MusicView) or not isinstance(anchor, Gtk.Button):
            return
        item = child.entries.get(anchor)
        if item is None:
            return
        actions = self.music_related_actions(item)
        if item.kind != "song":
            actions.insert(0, ("Open", lambda: self.open_music_item(item)))
        else:
            actions[:0] = [("Play", lambda: self.play_music_items([item])),
                           ("Play next", lambda: self.append_music(item, next_=True)),
                           ("Add to queue", lambda: self.append_music(item))]
            if self.music_access.playlists:
                actions.append(("Add to playlist…", lambda:
                                self.choose_music_playlist(child, anchor, item)))
            if (child.playlist is not None and self.music_access.owns(child.playlist)
                    and anchor in child.entry_positions):
                actions.append(("Remove from playlist", lambda:
                                self.remove_playlist_track(child, child.playlist, item,
                                                           child.entry_positions[anchor])))
        if not actions:
            return

        def selected(callback: Callable[[], None]) -> None:
            self.close_popover()
            callback()

        buttons = [dialog_button(name, lambda callback=callback: selected(callback), menu=True)
                   for name, callback in actions]
        self.show_popover(anchor, menu_list(buttons), buttons[0], title=item.title)

    def cycle_music_quality(self) -> None:
        profile = self.active_profile
        if profile is None:
            return
        quality = BITRATES[(BITRATES.index(self.music_bitrate) + 1) % len(BITRATES)]

        def saved(_: None) -> None:
            if self.active_profile is profile:
                self.music_bitrate = quality
                self.render_settings()

        self.run_db(lambda: profile.set_setting(QUALITY, quality), saved)

    def toggle_music_history(self) -> None:
        profile = self.active_profile
        if profile is None:
            return
        enabled = not self.music_history

        def saved(_: None) -> None:
            if self.active_profile is profile:
                self.music_history = enabled
                self.render_settings()

        self.run_db(lambda: profile.set_setting(HISTORY, enabled), saved)
