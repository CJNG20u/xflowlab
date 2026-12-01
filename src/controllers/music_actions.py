"""Remote music library mutations, guarded by the current profile and verified server role."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from gi.repository import Gtk

from ..music_actions import MusicAccess, access, edit_playlist, set_favorite
from ..music_library import MusicItem, group, items
from ..subsonic import SubsonicClient
from ..views.music import MusicView
from ..views.text_input import text_editor
from ..views.tv import dialog_button, menu_list


class MusicActionsController:
    def load_music_access(self, view: MusicView,
                          ready: Callable[[MusicAccess], None] | None = None) -> None:
        config = self.music_config

        def read() -> MusicAccess:
            with SubsonicClient(config) as client:
                return access(client)

        def loaded(rights: MusicAccess) -> None:
            self.music_access = rights
            if ready is not None:
                ready(rights)

        view.submit(read, loaded, lambda _error: None)

    def music_mutation(self, view: MusicView, command: Callable[[SubsonicClient], None],
                       message: str, done: Callable[[], None] | None = None) -> None:
        config = self.music_config

        def job() -> None:
            with SubsonicClient(config) as client:
                command(client)

        def changed(_: None) -> None:
            self.music_home = None
            if self.section() == "Music":
                self.prepare_music_home()
                self.restore_focus()
            self.notify(message)
            if done is not None and self.nav.get_visible_page().get_child() is view:
                done()

        view.submit(job, changed, self.notify)

    def name_music_playlist(self, view: MusicView, anchor: Gtk.Button,
                            playlist: MusicItem | None = None) -> None:
        label = "Rename playlist" if playlist else "Create playlist"

        def save(name: str) -> None:
            if not name.strip():
                self.notify("Enter a playlist name.")
                return
            self.close_popover()
            self.music_mutation(view, lambda client: edit_playlist(
                client, "rename" if playlist else "create", playlist, name=name),
                "Playlist renamed." if playlist else "Playlist created.",
                lambda: self.reload_music_page(replace(playlist, title=name.strip()) if playlist else None))

        body, focus = text_editor(playlist.title if playlist else "", save,
                                  placeholder="Playlist name", max_length=100)
        self.show_popover(anchor, body, focus, title=label)

    def reload_music_page(self, playlist: MusicItem | None = None) -> None:
        if self.section().startswith("Music · "):
            self.nav.pop()
        if playlist is None:
            current = self.nav.get_visible_page()
            if current.get_tag().startswith("Music · ") and current.get_title() == "Playlists":
                self.nav.pop()
            self.open_music_catalog("Playlists")
        else:
            self.open_music_item(playlist)

    def playlist_controls(self, view: MusicView, playlist: MusicItem) -> None:
        def loaded(rights: MusicAccess) -> None:
            if rights.owns(playlist):
                view.buttons([
                    ("Rename playlist", lambda button: self.name_music_playlist(view, button, playlist)),
                    ("Delete playlist", lambda button: self.confirm(
                        button, "Delete this playlist?", "Delete",
                        lambda: self.delete_music_playlist(view, playlist), detail=playlist.title)),
                ])
                view.focus_ready()

        self.load_music_access(view, loaded)

    def delete_music_playlist(self, view: MusicView, playlist: MusicItem) -> None:
        self.close_popover()
        self.music_mutation(view, lambda client: edit_playlist(client, "delete", playlist),
                            "Playlist deleted.", lambda: self.reload_music_page())

    def remove_playlist_track(self, view: MusicView, playlist: MusicItem,
                              track: MusicItem, index: int) -> None:
        self.music_mutation(view, lambda client: edit_playlist(
            client, "remove", playlist, track=track, index=index),
            "Removed from playlist.", lambda: self.reload_music_page(playlist))

    def choose_music_playlist(self, view: MusicView, anchor: Gtk.Button, track: MusicItem) -> None:
        config, rights = self.music_config, self.music_access

        def read() -> list[MusicItem]:
            with SubsonicClient(config) as client:
                answer = group(client.call("getPlaylists"), "playlists")
                return [playlist for playlist in items("playlist", answer.get("playlist"))
                        if rights.owns(playlist)][:500]

        def ready(playlists: list[MusicItem]) -> None:
            if self.nav.get_visible_page().get_child() is not view:
                return
            if not playlists:
                self.notify("Create a playlist you own from Music → Playlists.")
                return

            def add(playlist: MusicItem) -> None:
                self.close_popover()
                self.music_mutation(view, lambda client: edit_playlist(
                    client, "add", playlist, track=track), "Added to playlist.")

            cancel = dialog_button("Cancel", self.close_popover, menu=True)
            actions = [cancel, *(dialog_button(playlist.title, lambda item=playlist: add(item),
                                               menu=True) for playlist in playlists)]
            scroll = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=520)
            scroll.set_child(Gtk.Viewport(child=menu_list(actions), scroll_to_focus=True))
            self.show_popover(anchor, scroll, cancel, title="Add to playlist")

        self.notify("Loading playlists…")
        view.submit(read, ready, self.notify)

    def change_music_favorite(self, view: MusicView, item: MusicItem,
                              done: Callable[[bool], None] | None = None) -> None:
        enabled = not item.starred
        self.music_mutation(view, lambda client: set_favorite(client, item, enabled),
                            "Added to favorites." if enabled else "Removed from favorites.",
                            None if done is None else lambda: done(enabled))
