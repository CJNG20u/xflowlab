"""Profile-local audio playback, queue controls and the browsing dock."""
from __future__ import annotations

import hashlib
from collections.abc import Callable
from math import isfinite
from time import monotonic

from gi.repository import GLib, Gtk

from .. import layout
from ..music_library import MusicItem
from ..music_player import MusicPlayer
from ..music_queue import REPEAT, SETTING, MusicQueue
from ..playback_logic import format_time
from ..remote_input import Action
from ..views.common import label
from ..views.tv import dialog_button, menu_list

QUALITY = "music_bitrate"
BITRATES = (0, 320, 192, 128)


class MusicPlaybackController:
    def init_music_playback(self) -> None:
        self.music_queue = MusicQueue()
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
        self.music_playback_note = None
        self.music_playback_tag = ""
        self.music_queue_tag = ""
        self.music_queue_view = None
        self.music_queue_offset = 0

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

    def update_music_bar(self) -> None:
        track = self.music_queue.current
        browsing = self.section() not in ("Playback", self.music_playback_tag)
        visible = self.music_active and track is not None and browsing
        self.music_bar.set_visible(visible)
        if track is not None:
            abbreviated = track.title if len(track.title) < 54 else track.title[:51] + "…"
            self.music_now_button.set_label(f"Now playing · {abbreviated}")
        self.music_bar_button.set_label("Play" if self.music_paused else "Pause")
        if self.music_playback_note is not None:
            position = format_time(self.music_queue.position)
            duration = format_time(self.music_duration)
            title = track.title if track else "Queue is empty."
            if self.music_loading:
                time = "Loading audio…"
            elif track:
                time = f"{position} / {duration}"
            else:
                time = ""
            self.music_playback_note.set_label(f"{title}\n{time}")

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
        if not retry:
            self.music_retries = 0
        self.music_player.load(self.music_generation, url, self.music_queue.position,
                               self.music_volume, self.music_muted)
        self.persist_music_queue()
        self.update_music_bar()
        self.refresh_music_queue_view()

    def music_event(self, generation: int, key: str, value: object) -> None:
        if self.closed or generation != self.music_generation or not self.music_active:
            return
        if key == "loaded":
            self.music_loading = False
        elif key == "time-pos" and not self.music_loading and isinstance(value, (int, float)):
            if isfinite(value) and value >= 0:
                self.music_queue.position = float(value)
                now = monotonic()
                if now - self.music_last_save >= 10:
                    self.music_last_save = now
                    self.persist_music_queue()
        elif key == "duration" and isinstance(value, (int, float)) and isfinite(value):
            self.music_duration = float(value)
        elif key == "pause" and isinstance(value, bool):
            self.music_paused = value
        elif key == "volume" and isinstance(value, (int, float)):
            self.music_volume = float(value)
        elif key == "mute" and isinstance(value, bool):
            self.music_muted = value
        elif key == "ended":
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
            self.persist_music_queue()
        self.music_active = self.music_loading = False
        self.music_stopping = True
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
        view = self.push_music_page("Now playing")
        self.music_playback_tag = self.section()
        self.music_playback_note = label("", "section-title")
        view.content.append(self.music_playback_note)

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
                      ("−10 seconds", lambda _: self.music_player.command("seek", -10)),
                      ("+10 seconds", lambda _: self.music_player.command("seek", 10)),
                      ("Volume −", lambda _: self.music_player.command("add", "volume", -5)),
                      ("Volume +", lambda _: self.music_player.command("add", "volume", 5)),
                      ("Mute", lambda _: self.music_player.command("cycle", "mute")),
                      ("Queue", lambda _: self.open_music_queue()),
                      ("Stop", lambda _: self.stop_music()),
                      (f"Shuffle: {'On' if self.music_queue.shuffled else 'Off'}", toggle_shuffle),
                      (f"Repeat: {self.music_queue.repeat}", toggle_repeat)])
        shuffle, repeat = view.control_rows[-1]
        self.update_music_bar()
        self.restore_focus()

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
