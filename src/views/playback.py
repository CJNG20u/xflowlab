"""Playback overlay, progress snapshots and remote controls for one stream."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from math import ceil, isfinite
from time import monotonic

from gi.repository import GLib, Gtk

from ..db import Progress
from ..remote_input import Action
from .details import Playback
from .streams import Stream

SEEKS = {Action.DPAD_LEFT: -10, Action.DPAD_RIGHT: 10,
         Action.DPAD_UP: 60, Action.DPAD_DOWN: -60}


class PlaybackView(Gtk.Overlay):
    def __init__(self, request: Playback, save: Callable[[Progress], None],
                 failed: Callable[[str], None], next_episode: Callable[[], None] | None,
                 show_menu: Callable[[Gtk.Widget, Gtk.Widget, Gtk.Widget], None],
                 scrobble: Callable[[str, Progress], None] | None = None) -> None:
        super().__init__(focusable=True)
        self.add_css_class("playback")
        from ..player import Player

        self.player = Player()
        self.set_child(self.player)
        self.request = request
        self.save = save
        self.scrobble = scrobble
        self.failed = failed
        self.next_episode = next_episode
        self.show_menu = show_menu
        self.closed = self.started = self.ended = False
        self.watched = False
        self.last_sample: tuple[float, float] | None = None
        self.progress_timer = self.osd_timer = self.countdown_timer = 0
        self.osd = Gtk.Label(label="Opening stream…", halign=Gtk.Align.CENTER,
                             valign=Gtk.Align.START, margin_top=18, wrap=True)
        self.osd.add_css_class("playback-osd")
        self.add_overlay(self.osd)
        self.prompt = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8,
                              halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, visible=False)
        self.prompt.add_css_class("playback-osd")
        self.add_overlay(self.prompt)
        self.counter = Gtk.Label()
        self.prompt.append(self.counter)
        actions = Gtk.Box(spacing=8)
        self.prompt.append(actions)
        self.next_button = Gtk.Button(label="Next episode")
        self.next_button.connect("clicked", lambda _: self.advance())
        actions.append(self.next_button)
        self.stay = Gtk.Button(label="Stay here")
        self.stay.connect("clicked", lambda _: self.dismiss_countdown())
        actions.append(self.stay)
        self.player.connect("playback-started", self.on_started)
        self.player.connect("playback-error", lambda _, reason: self.on_error(reason))
        self.player.connect("codec-missing", lambda _, codec:
                            self.on_error(f"No working decoder for {codec}."))
        self.player.connect("eof", self.on_end)

    def start(self, stream: Stream, position: float, watched: bool,
              alang: str, slang: str, sub_scale: float = 1.0) -> None:
        self.watched = watched
        self.player.play(stream.url, position, stream.ytdl, alang=alang, slang=slang,
                         sub_scale=sub_scale, headers=stream.headers)

    def on_error(self, reason: str) -> None:
        if not self.closed:
            self.failed(reason)

    def on_started(self, _player: Gtk.Widget) -> None:
        if self.closed or self.started:
            return
        self.started = True
        self.osd.set_visible(False)
        self.send_scrobble("start", self.snapshot(persist=False))
        self.progress_timer = GLib.timeout_add(5000, self.tick)

    def snapshot(self, *, ended: bool = False, persist: bool = True) -> Progress | None:
        if not self.started:
            return None
        pos, duration = self.player.time_pos(), self.player.duration()
        if pos is not None and isfinite(pos):
            if duration is None or not isfinite(duration) or duration <= 0:
                duration = self.last_sample[1] if self.last_sample else 0
            self.last_sample = (max(0, pos), duration)
        if self.last_sample is None and persist:
            return None
        pos, duration = self.last_sample or (0, 0)
        if ended and duration > 0:
            pos = duration
        self.watched |= duration > 0 and pos >= 0.9 * duration
        video_id = self.request.video_id if self.request.type == "series" else ""
        item = Progress(self.request.type, self.request.meta_id, video_id, pos, duration,
                        self.watched, datetime.now(timezone.utc).isoformat())
        if persist:
            self.save(item)
        return item

    def send_scrobble(self, event: str, item: Progress | None) -> None:
        if self.scrobble is not None and item is not None:
            self.scrobble(event, item)

    def tick(self) -> bool:
        if not self.player.is_paused():
            self.snapshot()
        return GLib.SOURCE_CONTINUE

    def on_end(self, _player: Gtk.Widget) -> None:
        if self.closed or not self.started or self.ended:
            return
        self.ended = True
        self.clear_timer("progress_timer")
        self.send_scrobble("stop", self.snapshot(ended=True))
        if self.next_episode is None:
            self.show_osd("Playback ended")
            return
        self.clear_timer("osd_timer")
        self.osd.set_visible(False)
        self.deadline = monotonic() + 10
        self.prompt.set_visible(True)
        self.next_button.grab_focus()
        self.counter.set_label("Next episode in 10 s")
        self.countdown_timer = GLib.timeout_add(200, self.countdown)

    def countdown(self) -> bool:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            self.countdown_timer = 0
            self.advance()
            return GLib.SOURCE_REMOVE
        self.counter.set_label(f"Next episode in {ceil(remaining)} s")
        return GLib.SOURCE_CONTINUE

    def dismiss_countdown(self) -> None:
        self.clear_timer("countdown_timer")
        self.prompt.set_visible(False)
        self.grab_focus()
        self.show_osd("Playback ended")

    def advance(self) -> None:
        self.clear_timer("countdown_timer")
        if self.next_episode is not None:
            self.next_episode()

    def clear_timer(self, name: str) -> None:
        if source := getattr(self, name):
            GLib.source_remove(source)
            setattr(self, name, 0)

    def show_osd(self, message: str) -> None:
        self.clear_timer("osd_timer")
        self.osd.set_label(message)
        self.osd.set_visible(True)
        self.osd_timer = GLib.timeout_add_seconds(3, self.hide_osd)

    def hide_osd(self) -> bool:
        self.osd_timer = 0
        self.osd.set_visible(False)
        return GLib.SOURCE_REMOVE

    def handle_action(self, action: Action, focus: Gtk.Widget | None) -> bool:
        if self.prompt.get_visible():
            if action == Action.OK_SHORT and isinstance(focus, Gtk.Button):
                focus.emit("clicked")
            elif action in SEEKS:
                (self.stay if action == Action.DPAD_RIGHT else self.next_button).grab_focus()
        elif self.started and not self.ended:
            if action == Action.OK_SHORT:
                paused = self.player.toggle_pause()
                self.send_scrobble("pause" if paused else "start", self.snapshot(persist=paused))
                self.show_osd("Paused" if paused else "Playing")
            elif action in SEEKS:
                seconds = SEEKS[action]
                self.player.seek(seconds)
                self.show_osd(f"{seconds:+d} s")
            elif action == Action.OK_LONG:
                self.open_tracks()
        return True

    def open_tracks(self) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        first = None
        for kind, heading in (("audio", "Audio"), ("sub", "Subtitles")):
            body.append(Gtk.Label(label=heading, xalign=0))
            tracks: list[tuple[int | str, str, bool]] = self.player.tracks(kind)
            if kind == "sub":
                tracks.insert(0, ("no", "Off", not any(selected for _, _, selected in tracks)))
            if not tracks:
                body.append(Gtk.Label(label="No tracks available", xalign=0))
            for track_id, name, selected in tracks:
                button = Gtk.Button(label=f"✓ {name}" if selected else name)
                body.append(button)
                button.connect("clicked", self.choose_track, kind, track_id)
                first = first or button
        scroll = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=420,
                                    min_content_width=300)
        scroll.set_child(Gtk.Viewport(child=body, scroll_to_focus=True))
        self.show_menu(self, scroll, first)

    def choose_track(self, button: Gtk.Button, kind: str, track_id: int | str) -> None:
        self.player.select_track(kind, track_id)
        button.get_ancestor(Gtk.Popover).popdown()

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for name in ("progress_timer", "osd_timer", "countdown_timer"):
            self.clear_timer(name)
        try:
            if not self.ended:
                self.send_scrobble("stop", self.snapshot())
        finally:
            self.player.shutdown()
