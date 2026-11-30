"""Profile-local audio playback, queue controls and the browsing dock."""
from __future__ import annotations

import hashlib
import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import isfinite
from time import monotonic

from gi.repository import GLib, Gtk

from .. import layout
from ..music_actions import Listen, scrobble
from ..music_library import MusicItem
from ..music_player import MusicPlayer
from ..music_lyrics import fetch_lyrics
from ..subsonic import MusicError, SubsonicClient
from ..music_queue import REPEAT, SETTING, MusicQueue
from ..playback_prefs import premature_end
from ..remote_input import Action
from ..views.music import MusicView
from ..views.now_playing import NowPlayingView
from ..views.tv import dialog_button, menu_list

log = logging.getLogger(__name__)

QUALITY = "music_bitrate"
BITRATES = (0, 320, 192, 128)


class MusicPlaybackController:
    def init_music_playback(self) -> None:
        self.music_queue = MusicQueue()
        self.music_history = False
        self.music_listen = Listen()
        self.music_reports = ThreadPoolExecutor(max_workers=1, thread_name_prefix="music-history")
        self.music_player = MusicPlayer(self.music_event)
        self.music_generation = 0
        self.music_active = False
        self.music_loading = False
        self.music_stopping = False
        self.music_paused = False
        self.music_retries = 0
        self.music_volume = 100.0
        self.music_muted = False
        self.music_duration = 0.0
        self.music_bitrate = 0
        self.music_last_save = 0.0
        self.music_playback_view: NowPlayingView | None = None
        self.music_audio: dict[str, object] = {}
        self.music_favorite: Gtk.Widget | None = None
        self.music_playback_tag = ""
        self.music_queue_tag = ""
        self.music_queue_view = None
        self.music_queue_offset = 0
        self.music_playing_key: tuple[Gtk.Widget, str] | None = None

    def music_scope(self) -> str:
        config = self.music_config
        return hashlib.sha256(f"{config.server}\0{config.user}\0{config.api_key}".encode()).hexdigest()

    def load_music_queue(self, stored: object, bitrate: object) -> None:
        self.music_queue = MusicQueue.load(stored, self.music_scope())
        self.music_bitrate = bitrate if bitrate in BITRATES else 0

    def build_music_bar(self) -> Gtk.Box:
        box = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER, valign=Gtk.Align.END, visible=False)
        box.add_css_class("music-bar")
        size = layout.current
        box.set_margin_bottom(size.px(24))
        self.music_now_button = Gtk.Button(label="Now playing", css_classes=["pill"])
        self.music_now_button.connect("clicked", lambda _: self.open_music_playback())
        self.music_bar_button = Gtk.Button(label="Pause", css_classes=["pill"])
        self.music_bar_button.connect("clicked", lambda _: self.toggle_music_pause())
        box.append(self.music_now_button)
        box.append(self.music_bar_button)
        return box

    def prune_music_pages(self) -> None:
        stack = self.nav.get_navigation_stack()
        tags = {stack.get_item(index).get_tag() for index in range(stack.get_n_items())}
        for tag in tuple(self.last_focus):
            if tag.startswith("Music · ") and tag not in tags:
                self.last_focus.pop(tag, None)
        if self.music_playback_tag and self.music_playback_tag not in tags:
            self.music_playback_tag = ""
            self.music_playback_view = self.music_favorite = None
        if self.music_queue_tag and self.music_queue_tag not in tags:
            self.music_queue_tag = ""
            self.music_queue_view = None

    def update_music_bar(self) -> None:
        track = self.music_queue.current
        browsing = self.section() not in ("Playback", self.music_playback_tag)
        visible = self.music_active and track is not None and browsing
        self.music_bar.set_visible(visible)
        current = self.nav.get_visible_page().get_child()
        key = (current, track.id if self.music_active and track else "")
        if key != self.music_playing_key:
            self.music_playing_key = key
            if isinstance(current, MusicView):
                current.mark_playing()
        if track is not None:
            abbreviated = track.title if len(track.title) < 54 else track.title[:51] + "…"
            self.music_now_button.set_label(f"Now playing · {abbreviated}")
        self.music_bar_button.set_label("Play" if self.music_paused else "Pause")
        if view := self.music_playback_view:
            changed = view.track is None or track is None or view.track.id != track.id
            view.show_track(track, oled=self.appearance.oled)
            view.timing(self.music_queue.position, self.music_duration, self.music_loading)
            if self.music_favorite is not None:
                self.music_favorite.set_visible(track is not None)
                self.music_favorite.set_label("Unfavorite" if track and track.starred else "Favorite")
            view.show_audio_info(self.music_audio)
            if changed and track is not None and self.section() == self.music_playback_tag:
                self.load_music_lyrics(view, track)

    def start_music_ambient(self) -> None:
        track = self.music_queue.current
        if not self.music_active or track is None or not self.appearance.music_ambient:
            return
        art = self.music_proxy.url(self.local.base() if self.local else "",
                                   "getCoverArt", track.artwork)
        prefs = self.ambient_prefs
        if self.appearance.oled:
            prefs = replace(prefs, mode="Black")
        name = " · ".join(filter(None, (track.title, track.artist)))
        self.ambient.start(replace(prefs, clock=True), [art] if art else [], caption=name)

    def persist_music_queue(self) -> None:
        profile = self.active_profile
        if profile is not None and self.music_config.server and not self.profile_lock.kids:
            stored = self.music_queue.dump(self.music_scope())
            self.worker.submit(profile.set_setting, SETTING, stored)

    def play_music_items(self, tracks: list[MusicItem], *, shuffled: bool = False) -> None:
        self.music_queue.replace(tracks, shuffled=shuffled)
        self.play_music_queue()

    def play_music_queue(self, *, retry: bool = False) -> None:
        track = self.music_queue.current
        if track is None or self.profile_lock.kids or not self.music_config.server:
            return
        if self.playback is not None:
            self.stop_playback()
        url = self.music_proxy.url(self.local.base() if self.local else "", "stream", track.id,
                                   self.music_bitrate)
        if not url:
            self.notify("The local music relay is unavailable.")
            return
        self.music_generation += 1
        self.music_active = self.music_loading = True
        self.music_stopping = False
        self.music_paused = False
        self.music_duration = float(track.duration)
        self.music_audio.clear()
        if not retry:
            self.music_retries = 0
            self.music_listen = Listen()
        else:
            self.music_listen.previous = None
        self.music_player.load(self.music_generation, url, self.music_queue.position,
                               self.music_volume, self.music_muted)
        self.persist_music_queue()
        self.update_music_bar()
        self.refresh_music_queue_view()
        if self.ambient.active and self.ambient.caption.get_visible():
            self.start_music_ambient()

    def music_event(self, generation: int, key: str, value: object) -> None:
        if self.closed or generation != self.music_generation or not self.music_active:
            return
        if key == "loaded":
            self.music_loading = False
            if not self.music_listen.reported:
                self.music_listen.reported = True
                self.report_music_listen(submission=False)
        elif key == "time-pos" and not self.music_loading and isinstance(value, (int, float)):
            if isfinite(value) and value >= 0:
                self.music_queue.position = float(value)
                now = monotonic()
                self.music_listen.sample(float(value), now, paused=self.music_paused)
                if now - self.music_last_save >= 10:
                    self.music_last_save = now
                    self.persist_music_queue()
        elif key == "duration" and isinstance(value, (int, float)) and isfinite(value):
            self.music_duration = float(value)
        elif key == "pause" and isinstance(value, bool):
            self.music_paused = value
            if value:
                self.music_listen.previous = None
        elif key == "volume" and isinstance(value, (int, float)):
            self.music_volume = float(value)
        elif key == "mute" and isinstance(value, bool):
            self.music_muted = value
        elif key in ("audio-codec-name", "audio-bitrate", "audio-params"):
            self.music_audio[key] = value
        elif key == "ended":
            if premature_end(self.music_queue.position, self.music_duration, network=True):
                self.music_event(generation, "failed", None)
                return
            self.complete_music_listen()
            if self.music_queue.advance(1, automatic=True):
                self.play_music_queue()
                return
            self.music_queue.position = 0
            self.stop_music()
            return
        elif key == "failed":
            if self.music_retries < 2:
                self.music_retries += 1
                self.notify(f"Reconnecting to the music server ({self.music_retries}/2)…")
                self.play_music_queue(retry=True)
                return
            self.stop_music()
            self.notify("Could not play this music track. Open the queue to retry.")
        self.update_music_bar()

    def stop_music(self, after: Callable[[], None] | None = None) -> None:
        if not self.music_active and not self.music_stopping:
            if after is not None:
                after()
            return
        if self.music_active:
            self.complete_music_listen()
            self.persist_music_queue()
        self.music_active = self.music_loading = False
        self.music_stopping = True
        if hasattr(self, "ambient") and self.ambient.active and self.ambient.caption.get_visible():
            self.ambient.stop()
        self.music_generation += 1
        generation = self.music_generation
        self.update_music_bar()

        def done() -> bool:
            if generation == self.music_generation:
                self.music_stopping = False
                if after is not None and not self.closed:
                    after()
            return GLib.SOURCE_REMOVE

        self.music_player.stop(generation, done)

    def toggle_music_pause(self) -> None:
        if self.music_active:
            self.music_player.command("cycle", "pause")
        else:
            self.play_music_queue()

    def move_music(self, offset: int) -> None:
        if offset < 0 and self.music_active and self.music_queue.position > 3:
            self.music_player.command("seek", 0, "absolute")
        elif self.music_queue.advance(offset):
            self.play_music_queue()

    def music_controls(self, action: Action, focus: Gtk.Widget | None) -> bool:
        if not self.music_active:
            return False
        if action == Action.PLAY_PAUSE:
            self.toggle_music_pause()
            return True
        if action in (Action.VOLUME_UP, Action.VOLUME_DOWN, Action.MUTE):
            if action == Action.MUTE:
                self.music_player.command("cycle", "mute")
            else:
                self.music_player.command("add", "volume", 5 if action == Action.VOLUME_UP else -5)
            return True
        if action == Action.MUSIC_NEXT:
            self.move_music(1)
            return True
        if action == Action.MUSIC_PREVIOUS:
            self.move_music(-1)
            return True
        if action == Action.MEDIA_STOP:
            self.stop_music()
            return True
        if (self.music_playback_view is not None and focus is self.music_playback_view.timeline
                and action in (Action.DPAD_LEFT, Action.DPAD_RIGHT)):
            self.music_player.command("seek", -10 if action == Action.DPAD_LEFT else 10)
            return True
        if action == Action.INFO:
            self.open_music_playback()
            return True
        bar = (self.music_now_button, self.music_bar_button)
        if focus in bar:
            if action in (Action.DPAD_UP, Action.DPAD_DOWN):
                self.restore_focus()
            elif action == Action.DPAD_LEFT:
                bar[0].grab_focus()
            elif action == Action.DPAD_RIGHT:
                bar[1].grab_focus()
            else:
                return False
            return True
        return False

    def open_music_playback(self) -> None:
        if self.section() == self.music_playback_tag or self.music_queue.current is None:
            return
        view = self.push_music_page("Now playing", NowPlayingView)
        self.music_playback_tag = self.section()
        self.music_playback_view = view
        view.seek = lambda seconds: self.music_player.command("seek", seconds, "absolute")

        def toggle_shuffle(_button: Gtk.Button) -> None:
            self.music_queue.toggle_shuffle()
            shuffle.set_label(f"Shuffle: {'On' if self.music_queue.shuffled else 'Off'}")
            self.persist_music_queue()

        def toggle_repeat(_button: Gtk.Button) -> None:
            queue = self.music_queue
            queue.repeat = REPEAT[(REPEAT.index(queue.repeat) + 1) % len(REPEAT)]
            repeat.set_label(f"Repeat: {queue.repeat}")
            self.persist_music_queue()

        view.buttons([("Previous", lambda _: self.move_music(-1)),
                      ("Play / Pause", lambda _: self.toggle_music_pause()),
                      ("Next", lambda _: self.move_music(1)),
                      ("Queue", lambda _: self.open_music_queue()),
                      ("Favorite", lambda _: self.favorite_music()),
                      ("Volume −", lambda _: self.music_player.command("add", "volume", -5)),
                      ("Volume +", lambda _: self.music_player.command("add", "volume", 5)),
                      ("Mute", lambda _: self.music_player.command("cycle", "mute")),
                      ("Stop", lambda _: self.stop_music()),
                      ("Back", lambda _: self.handle_back()),
                      (f"Shuffle: {'On' if self.music_queue.shuffled else 'Off'}", toggle_shuffle),
                      (f"Repeat: {self.music_queue.repeat}", toggle_repeat)])
        shuffle, repeat = view.control_rows[-1]
        self.music_favorite = view.control_rows[1][4]
        view.add_lyrics_controls()
        self.update_music_bar()
        self.restore_focus()

    def load_music_lyrics(self, view: NowPlayingView, track: MusicItem) -> None:
        config = self.music_config

        def load():
            with SubsonicClient(config) as client:
                return fetch_lyrics(client, track)

        def ready(lyrics) -> None:
            if self.music_playback_view is view and view.track is not None and view.track.id == track.id:
                view.set_lyrics(lyrics)
                view.timing(self.music_queue.position, self.music_duration, self.music_loading)

        view.submit(load, ready, lambda _error: None)

    def report_music_listen(self, *, submission: bool) -> None:
        track, config = self.music_queue.current, self.music_config
        if not self.music_history or track is None or self.profile_lock.kids:
            return

        def job() -> None:
            try:
                with SubsonicClient(config) as client:
                    scrobble(client, track, submission=submission)
            except MusicError:
                log.info("Music server did not accept a playback report")

        self.music_reports.submit(job)

    def complete_music_listen(self) -> None:
        if self.music_history and self.music_listen.ready(self.music_duration):
            self.report_music_listen(submission=True)

    def favorite_music(self) -> None:
        track = self.music_queue.current
        view = self.music_playback_view
        if track is None or view is None:
            return

        def saved(enabled: bool) -> None:
            self.music_queue.tracks[:] = [
                replace(item, starred=enabled) if item.id == track.id else item
                for item in self.music_queue.tracks]
            self.persist_music_queue()
            self.update_music_bar()

        self.change_music_favorite(view, track, saved)

    def open_music_queue(self) -> None:
        view = self.push_music_page("Music queue")
        self.music_queue_view, self.music_queue_tag = view, self.section()
        self.music_queue_offset = max(0, self.music_queue.index // 20 * 20)

        def clear(anchor: Gtk.Button) -> None:
            def confirmed() -> None:
                self.close_popover()
                self.music_queue.replace([])
                self.stop_music()
                self.persist_music_queue()
                self.refresh_music_queue_view()

            self.confirm(anchor, "Clear the music queue?", "Clear", confirmed)

        view.buttons([("Clear queue", clear)])
        self.refresh_music_queue_view()

    def refresh_music_queue_view(self, selected: int | None = None) -> None:
        view = self.music_queue_view
        if view is None or self.section() != self.music_queue_tag:
            return
        for row in view.control_rows[1:]:
            view.content.remove(row[0].get_parent())
        del view.control_rows[1:]
        last = max(0, (len(self.music_queue.tracks) - 1) // 20 * 20)
        start = self.music_queue_offset = min(self.music_queue_offset, last)
        for index, track in enumerate(self.music_queue.tracks[start:start + 20], start):
            name = f"{index + 1}. {track.title}"
            if index == self.music_queue.index:
                name = ("Playing · " if self.music_active else "Selected · ") + name
            view.buttons([(name, lambda button, index=index: self.music_queue_options(button, index))])
            if index == selected:
                view.control_rows[-1][0].grab_focus()
        if start or len(self.music_queue.tracks) > start + 20:
            def page(offset: int) -> None:
                self.music_queue_offset = offset
                self.refresh_music_queue_view(offset)

            buttons = []
            if start:
                buttons.append(("Previous page", lambda _: page(start - 20)))
            if len(self.music_queue.tracks) > start + 20:
                buttons.append(("Next page", lambda _: page(start + 20)))
            view.buttons(buttons)
        self.content_ready(self.section())

    def music_queue_options(self, anchor: Gtk.Button, index: int) -> None:
        if not 0 <= index < len(self.music_queue.tracks):
            return
        track = self.music_queue.tracks[index]

        def play() -> None:
            self.music_queue.index, self.music_queue.position = index, 0
            self.play_music_queue()

        def remove() -> None:
            current = self.music_queue.index == index
            self.music_queue.remove(index)
            if current and self.music_active:
                self.play_music_queue() if self.music_queue.current else self.stop_music()
            self.persist_music_queue()
            self.refresh_music_queue_view(min(index, len(self.music_queue.tracks) - 1))

        def move(offset: int) -> None:
            self.music_queue.move(index, offset)
            self.persist_music_queue()
            self.refresh_music_queue_view(index + offset)

        actions = [("Play", play), ("Remove", remove)]
        if index:
            actions.append(("Move up", lambda: move(-1)))
        if index + 1 < len(self.music_queue.tracks):
            actions.append(("Move down", lambda: move(1)))

        def chosen(callback: Callable[[], None]) -> None:
            self.close_popover()
            callback()

        buttons = [dialog_button(name, lambda cb=cb: chosen(cb), menu=True)
                   for name, cb in actions]
        self.show_popover(anchor, menu_list(buttons), buttons[0], title=track.title)

    def append_music(self, track: MusicItem, *, next_: bool = False) -> None:
        self.music_queue.add(track, next_=next_)
        self.persist_music_queue()
        self.notify("Set to play next." if next_ else "Added to the music queue.")
