"""Playback overlay, progress snapshots and remote controls for one stream."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from math import ceil, isfinite
from time import monotonic

from gi.repository import GLib, Gtk, Pango

from ..db import Progress
from ..playback_logic import Scrubber, format_time
from ..diagnostics import playback_lines
from ..external_subtitles import ExternalSubtitle, SubtitlePrefs, best, language
from ..skip_segments import MODES as SKIP_MODES, Segment, SkipPrefs, active, chapter_segments, fits
from ..playback_prefs import (
    PlaybackPrefs, Recovery, SeriesPrefs, delay_label, premature_end, speed_label, still_watching_due,
)
from ..remote_input import Action, iter_popovers
from .details import Playback
from .streams import Stream

HUD_TIMEOUT_S = 4
ASPECTS = ("Auto", "16:9", "4:3", "2.35:1", "Fill")

SEEKS = {Action.DPAD_LEFT: -10, Action.DPAD_RIGHT: 10,
         Action.DPAD_UP: 60, Action.DPAD_DOWN: -60}


class PlaybackView(Gtk.Overlay):
    def __init__(self, request: Playback, save: Callable[[Progress], None],
                 failed: Callable[[str], None], next_episode: Callable[[bool], None] | None,
                 show_menu: Callable[[Gtk.Widget, Gtk.Widget, Gtk.Widget], None],
                 scrobble: Callable[[str, Progress], None] | None = None, *,
                 heading: str = "", subheading: str = "",
                 episodes: list[tuple[str, str]] | None = None,
                 play_episode: Callable[[str], None] | None = None,
                 switch_stream: Callable[[], None] | None = None,
                 started: Callable[[], None] | None = None,
                 prefs: PlaybackPrefs | None = None, series: SeriesPrefs | None = None,
                 series_changed: Callable[[SeriesPrefs], None] | None = None,
                 chain: int = 0, keep_awake: Callable[[bool], None] | None = None,
                 skip: SkipPrefs | None = None, skip_series: str | None = None,
                 skip_series_changed: Callable[[str | None], None] | None = None,
                 subtitle_prefs: SubtitlePrefs | None = None,
                 load_subtitle: Callable[[ExternalSubtitle, int], None] | None = None,
                 subtitle_chosen: Callable[[str], None] | None = None,
                 provider: str = "", audio_offset_ms: int = 0,
                 match_refresh: Callable[[float | None], None] | None = None) -> None:
        super().__init__(focusable=True)
        self.started_callback = started
        self.prefs = prefs or PlaybackPrefs()
        self.series = series or SeriesPrefs()
        self.series_changed = series_changed
        self.chain = chain  # episodes auto-played in a row without a button press
        self.keep_awake = keep_awake
        self.awake = False
        self.recovery = Recovery(self.prefs.retries)
        self.reconnecting = False
        self.paused_before_reconnect = False
        self.explicit_tracks: dict[str, int | str] = {}
        self.explicit_secondary: int | str | None = None
        self.external_track: tuple[str, ExternalSubtitle] | None = None
        self.buffering = False
        self.stream: Stream | None = None
        self.play_options: dict[str, object] = {}
        self.skip_prefs = skip or SkipPrefs()
        self.skip_series = skip_series if skip_series in SKIP_MODES else None
        self.skip_series_changed = skip_series_changed
        self.online_segments: list[Segment] = []
        self.skipped: set[tuple[str, float]] = set()
        self.subtitle_prefs = subtitle_prefs or SubtitlePrefs()
        self.load_subtitle = load_subtitle
        self.subtitle_ticket = 0
        self.subtitle_chosen = subtitle_chosen
        self.external: list[ExternalSubtitle] | None = None  # None = still searching
        self.auto_subtitle_done = False
        self.provider = provider
        self.audio_offset_ms = audio_offset_ms  # Settings → Audio sync, added to the series one
        self.match_refresh = match_refresh
        self.drops: tuple[float, int] | None = None
        self.drop_warned = False
        # Playback info (HUD → Options): real values from libmpv, refreshed every second.
        self.info = Gtk.Grid(column_spacing=24, row_spacing=4, halign=Gtk.Align.END,
                             valign=Gtk.Align.START, margin_top=24, margin_end=24, visible=False,
                             can_target=False)
        self.info.add_css_class("playback-osd")
        self.info_labels: dict[str, Gtk.Label] = {}
        self.add_overlay(self.info)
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
        # A missing decoder is not a network drop: never retried.
        self.player.connect("codec-missing", lambda _, codec: None if self.closed else
                            self.failed(f"No working decoder for {codec}."))
        self.player.connect("eof", self.on_end)
        self.player.connect("buffering", lambda _, percent: self.on_buffering(percent))
        self.episodes = episodes or []
        self.play_episode = play_episode
        self.switch_stream = switch_stream
        self.scrubber = Scrubber()
        self.hud_timer = self.clock_timer = 0
        self.skip_seek: float | None = None
        self.build_hud(heading, subheading)

    # -- HUD ----------------------------------------------------------------- #

    def build_hud(self, heading: str, subheading: str) -> None:
        self.hud = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, visible=False,
                           valign=Gtk.Align.END, hexpand=True)
        self.hud.add_css_class("player-hud")
        self.add_overlay(self.hud)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        name = Gtk.Label(label=heading, xalign=0)
        name.add_css_class("row-title")
        titles.append(name)
        if subheading:
            line = Gtk.Label(label=subheading, xalign=0)
            line.add_css_class("secondary")
            titles.append(line)
        self.hud.append(titles)
        self.seekbar = Gtk.Button()
        self.seekbar.add_css_class("seekbar")
        bar = Gtk.Box(spacing=14)
        self.elapsed = Gtk.Label(label="0:00")
        self.progress = Gtk.ProgressBar(hexpand=True, valign=Gtk.Align.CENTER)
        self.remaining = Gtk.Label(label="--:--")
        for widget in (self.elapsed, self.progress, self.remaining):
            bar.append(widget)
        self.seekbar.set_child(bar)
        self.seekbar.update_property([Gtk.AccessibleProperty.LABEL], ["Seek"])
        self.seekbar.connect("clicked", lambda _: self.toggle_pause())
        self.hud.append(self.seekbar)
        self.actions = Gtk.Box(spacing=10)
        self.hud.append(self.actions)
        self.action_buttons: list[Gtk.Button] = []
        self.play_pause = self.action("Pause", self.toggle_pause)
        self.action("Audio", lambda: self.open_tracks(("audio",)))
        self.action("Subtitles", lambda: self.open_tracks(("sub",)))
        self.aspect_button = self.action("Aspect · Auto", self.open_aspect)
        if self.episodes and self.play_episode is not None:
            self.action("Episodes", self.open_episodes)
        if self.switch_stream is not None:
            self.action("Streams", self.switch_stream)
        self.options_button = self.action("Options", self.open_options)
        self.skip_button = Gtk.Button(label="Skip intro", visible=False,
                                      halign=Gtk.Align.END, valign=Gtk.Align.END,
                                      margin_end=40, margin_bottom=40)
        self.skip_button.add_css_class("suggested-action")
        self.skip_button.connect("clicked", lambda _: self.skip())
        self.add_overlay(self.skip_button)

    def action(self, label: str, callback: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _: callback())
        self.actions.append(button)
        self.action_buttons.append(button)
        return button

    @property
    def hud_visible(self) -> bool:
        return self.hud.get_visible()

    def show_hud(self, focus: Gtk.Widget | None = None) -> None:
        if self.closed:
            return
        self.hud.set_visible(True)
        self.update_hud()
        (focus or self.seekbar).grab_focus()
        self.touch_hud()
        if not self.clock_timer:
            self.clock_timer = GLib.timeout_add(500, self.clock)

    def touch_hud(self) -> None:
        """Restart the auto-hide countdown (any key while the HUD is up)."""
        self.clear_timer("hud_timer")
        if not self.player.is_paused():
            self.hud_timer = GLib.timeout_add_seconds(HUD_TIMEOUT_S, self.auto_hide)

    def auto_hide(self) -> bool:
        self.hud_timer = 0
        if any(pop.get_visible() for pop in iter_popovers(self)):
            self.touch_hud()  # keep the HUD while a track/aspect/episode menu is open
        else:
            self.hide_hud()
        return GLib.SOURCE_REMOVE

    def hide_hud(self) -> bool:
        """Returns True if the HUD was showing (so Back only closes it)."""
        if not self.hud.get_visible():
            return False
        self.hud.set_visible(False)
        self.clear_timer("hud_timer")
        self.grab_focus()
        return True

    def clock(self) -> bool:
        if self.closed:
            self.clock_timer = 0
            return GLib.SOURCE_REMOVE
        self.update_hud()
        self.update_skip()
        self.check_refresh()
        if self.info.get_visible():
            self.update_info()
        self.watch_drops()
        return GLib.SOURCE_CONTINUE

    def check_refresh(self) -> None:
        if not self.started or self.match_refresh is None:
            return
        fps = self.player.video_fps()
        if fps is not None and isfinite(fps) and fps > 0:
            match, self.match_refresh = self.match_refresh, None
            match(fps)

    def watch_drops(self) -> None:
        """Sample frame counters while playing without collecting the full diagnostic report."""
        now = monotonic()
        if (not self.started or self.drop_warned or self.player.is_paused()
                or self.drops is not None and now - self.drops[0] < 10):
            return
        dropped = self.player.frame_drops()
        if self.drops is not None and dropped - self.drops[1] > 60:
            self.drop_warned = True
            self.show_osd("Frames are being dropped. Try Hardware decoding: VA-API, "
                          "Scaling: Fast, or a lower resolution stream.")
        self.drops = (now, dropped)

    def update_hud(self) -> None:
        pos, duration = self.player.time_pos(), self.player.duration()
        self.elapsed.set_label(format_time(pos))
        if duration and pos is not None and duration > 0:
            self.progress.set_fraction(max(0.0, min(1.0, pos / duration)))
            self.remaining.set_label("-" + format_time(max(0.0, duration - pos)))
        self.play_pause.set_label("Play" if self.player.is_paused() else "Pause")

    def set_online_segments(self, segments: list[Segment]) -> None:
        """Timestamps from IntroDB/AniSkip, arriving after playback started."""
        if not self.closed:
            self.online_segments = segments

    def segments(self) -> list[Segment]:
        """Provider timestamps that fit this file, plus chapter markers they don't cover."""
        duration = self.player.duration()
        online = fits(self.online_segments, duration)
        chapters = [segment for segment in chapter_segments(self.player.chapters(), duration)
                    if not any(item.start < segment.end and segment.start < item.end
                               for item in online)]
        return sorted(online + chapters, key=lambda segment: segment.start)

    @property
    def effective_skip(self) -> SkipPrefs:
        return self.skip_prefs.for_series(self.skip_series)

    def update_skip(self) -> None:
        segment = None
        if self.started and not self.ended:
            segment = active(self.segments(), self.player.time_pos(), self.effective_skip)
        if segment is not None and self.effective_skip.mode == "Automatic":
            key = (segment.kind, segment.start)
            if key not in self.skipped:
                self.skipped.add(key)
                self.player.seek_absolute(segment.end)
                self.show_osd(segment.label.replace("Skip", "Skipped"))
            segment = None
        if segment is None:
            if self.skip_button.get_visible():
                had_focus = self.skip_button.has_focus()
                self.skip_button.set_visible(False)
                self.skip_seek = None
                if had_focus:
                    self.grab_focus()
            return
        self.skip_seek = segment.end
        self.skip_button.set_label(segment.label)
        if not self.skip_button.get_visible():
            self.skip_button.set_visible(True)
            if not self.hud_visible and not self.prompt.get_visible():
                self.skip_button.grab_focus()

    def skip(self) -> None:
        if self.skip_seek is not None:
            self.player.seek_absolute(self.skip_seek)
            self.show_osd(self.skip_button.get_label().replace("Skip", "Skipped"))
        self.skip_button.set_visible(False)
        self.skip_seek = None
        self.grab_focus()

    def toggle_pause(self) -> None:
        paused = self.player.toggle_pause()
        self.send_scrobble("pause" if paused else "start", self.snapshot(persist=paused))
        self.play_pause.set_label("Play" if paused else "Pause")
        if self.hud_visible:
            self.touch_hud()
        else:
            self.show_osd("Paused" if paused else "Playing")

    def open_aspect(self) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        current = self.aspect_button.get_label().removeprefix("Aspect · ")
        first = None
        for mode in ASPECTS:
            button = Gtk.Button(label=f"✓ {mode}" if mode == current else mode)
            button.connect("clicked", self.choose_aspect, mode)
            body.append(button)
            if first is None or mode == current:
                first = button
        self.show_menu(self.aspect_button, body, first)

    def choose_aspect(self, button: Gtk.Button, mode: str) -> None:
        self.player.set_aspect(mode)
        self.aspect_button.set_label(f"Aspect · {mode}")
        button.get_ancestor(Gtk.Popover).popdown()

    def open_episodes(self) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        first = None
        for video_id, name in self.episodes:
            current = video_id == self.request.video_id
            button = Gtk.Button(label=f"▶ {name}" if current else name)
            button.connect("clicked", self.choose_episode, video_id)
            body.append(button)
            if first is None or current:
                first = button
        scroll = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=480,
                                    min_content_width=420)
        scroll.set_child(Gtk.Viewport(child=body, scroll_to_focus=True))
        anchor = next(button for button in self.action_buttons
                      if button.get_label() == "Episodes")
        self.show_menu(anchor, scroll, first)

    def choose_episode(self, button: Gtk.Button, video_id: str) -> None:
        button.get_ancestor(Gtk.Popover).popdown()
        if video_id != self.request.video_id and self.play_episode is not None:
            self.play_episode(video_id)

    def start(self, stream: Stream, position: float, watched: bool,
              alang: str, slang: str, sub_scale: float = 1.0, *,
              sub_options: dict[str, str] | None = None, hwdec: str = "",
              forced_only: bool = False, subtitles_off: bool = False,
              options: dict[str, str] | None = None) -> None:
        self.watched = watched
        if hwdec:
            self.player.apply_settings(hwdec=hwdec)
        self.stream = stream
        self.play_options = {"alang": alang, "slang": slang, "sub_scale": sub_scale,
                             "headers": stream.headers, "sub_options": sub_options or {},
                             "forced_only": forced_only, "subtitles_off": subtitles_off,
                             "options": options or {}}
        self.subtitles_off = subtitles_off
        self.player.play(stream.url, position, stream.ytdl, **self.play_options)

    def on_error(self, reason: str) -> None:
        if self.closed:
            return
        if self.stream is not None and self.recovery.should_retry(self.started, monotonic()):
            # A drop mid-playback: reopen the same stream where it stopped.
            if not self.reconnecting:
                self.paused_before_reconnect = self.player.is_paused()
            self.reconnecting = True
            position = self.last_sample[0] if self.last_sample else 0
            attempt = f"{self.recovery.used}/{self.recovery.limit}"
            self.show_osd(f"Connection lost. Reconnecting ({attempt})…", persist=True)
            try:
                self.player.play(self.stream.url, position, self.stream.ytdl,
                                 **self.play_options)
                return
            except Exception:  # the renderer is gone; report the original error
                pass
        self.failed(reason)

    def on_buffering(self, percent: int) -> None:
        """Network wait vs. a real error: buffering only ever shows this note."""
        if self.closed:
            return
        if percent < 0:
            if self.buffering:
                self.buffering = False
                self.hide_osd()
            return
        self.buffering = True
        self.show_osd(f"Buffering… {percent} %", persist=True)

    def on_started(self, _player: Gtk.Widget) -> None:
        if self.closed:
            return
        if self.started:  # reopened after a dropped connection
            if not self.reconnecting:
                return
            self.reconnecting = False
            self.hide_osd()
            self.apply_series()
            self.restore_tracks()
            if self.paused_before_reconnect:
                self.player.toggle_pause()
            return
        self.started = True
        self.osd.set_visible(False)
        self.apply_series()
        self.auto_subtitles()
        self.check_refresh()
        if self.prefs.keep_awake and self.keep_awake is not None and not self.awake:
            self.awake = True
            self.keep_awake(True)
        if self.started_callback is not None:
            self.started_callback()
        self.send_scrobble("start", self.snapshot(persist=False))
        self.progress_timer = GLib.timeout_add(5000, self.tick)
        if not self.clock_timer:
            self.clock_timer = GLib.timeout_add(500, self.clock)

    def snapshot(self, *, ended: bool = False, persist: bool = True) -> Progress | None:
        if not self.started:
            return None
        pos, duration = self.player.time_pos(), self.player.duration()
        if not self.reconnecting and pos is not None and isfinite(pos):
            if duration is None or not isfinite(duration) or duration <= 0:
                duration = self.last_sample[1] if self.last_sample else 0
            self.last_sample = (max(0, pos), duration)
        if self.last_sample is None and persist:
            return None
        pos, duration = self.last_sample or (0, 0)
        if ended and duration > 0:
            pos = duration
        self.watched |= duration > 0 and pos >= self.prefs.watched_fraction * duration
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
        if not (self.reconnecting or self.buffering or self.player.is_paused()):
            self.snapshot()
            position = self.player.time_pos()
            self.recovery.played(monotonic(), position if position is not None
                                 and isfinite(position) else None)
        else:
            self.recovery.played(monotonic(), None)
        return GLib.SOURCE_CONTINUE

    def on_end(self, _player: Gtk.Widget) -> None:
        if self.closed or not self.started or self.ended:
            return
        if self.reconnecting:
            return
        current = self.snapshot(persist=False)
        if current is not None and premature_end(current.position_s, current.duration_s,
                                                  network=self.stream is not None):
            self.on_error("Playback ended before the stream finished.")
            return
        self.ended = True
        self.hide_hud()  # the next-episode prompt needs focus, not the HUD
        self.skip_button.set_visible(False)
        self.clear_timer("progress_timer")
        self.send_scrobble("stop", self.snapshot(ended=True))
        if self.next_episode is None:
            self.show_osd("Playback ended")
            return
        self.clear_timer("osd_timer")
        self.osd.set_visible(False)
        self.prompt.set_visible(True)
        self.next_button.grab_focus()
        if still_watching_due(self.chain, self.prefs):
            # Several episodes played on their own: ask instead of counting down.
            self.counter.set_label("Are you still watching?")
            self.next_button.set_label("Keep watching")
            self.stay.set_label("Stop")
            return
        self.deadline = monotonic() + self.prefs.countdown_s
        self.counter.set_label(f"Next episode in {self.prefs.countdown_s} s")
        self.countdown_timer = GLib.timeout_add(200, self.countdown)

    def countdown(self) -> bool:
        remaining = self.deadline - monotonic()
        if remaining <= 0:
            self.countdown_timer = 0
            self.advance(automatic=True)
            return GLib.SOURCE_REMOVE
        self.counter.set_label(f"Next episode in {ceil(remaining)} s")
        return GLib.SOURCE_CONTINUE

    def dismiss_countdown(self) -> None:
        self.clear_timer("countdown_timer")
        self.prompt.set_visible(False)
        self.grab_focus()
        self.show_osd("Playback ended")

    def advance(self, *, automatic: bool = False) -> None:
        self.clear_timer("countdown_timer")
        if self.next_episode is not None:
            self.next_episode(automatic)

    def clear_timer(self, name: str) -> None:
        if source := getattr(self, name):
            GLib.source_remove(source)
            setattr(self, name, 0)

    def show_osd(self, message: str, *, persist: bool = False) -> None:
        self.clear_timer("osd_timer")
        self.osd.set_label(message)
        self.osd.set_visible(True)
        if not persist:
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
            return True
        if not self.started or self.ended:
            return True
        if self.hud_visible:
            return self.hud_action(action, focus)
        if focus is self.skip_button and self.skip_button.get_visible():
            if action == Action.OK_SHORT:
                self.skip()
                return True
            if action in (Action.DPAD_UP, Action.DPAD_DOWN):
                self.grab_focus()  # move off the skip button; the next press seeks
                return True
        if action == Action.OK_SHORT:
            self.toggle_pause()
            self.show_hud()
        elif action in (Action.DPAD_LEFT, Action.DPAD_RIGHT):
            self.seek_step(1 if action == Action.DPAD_RIGHT else -1)
        elif action in SEEKS:
            seconds = SEEKS[action]
            self.player.seek(seconds)
            self.show_osd(f"{seconds:+d} s")
        elif action == Action.OK_LONG:
            self.open_tracks()
        return True

    def seek_step(self, direction: int) -> None:
        seconds = self.scrubber.step(monotonic(), direction, self.prefs.seek_s)
        self.player.seek(seconds)
        if self.hud_visible:
            self.update_hud()
        else:
            self.show_osd(f"{seconds:+d} s")

    def hud_action(self, action: Action, focus: Gtk.Widget | None) -> bool:
        self.touch_hud()
        if focus is self.seekbar or focus not in self.action_buttons:
            if action in (Action.DPAD_LEFT, Action.DPAD_RIGHT):
                self.seek_step(1 if action == Action.DPAD_RIGHT else -1)
            elif action == Action.DPAD_DOWN:
                self.action_buttons[0].grab_focus()
            elif action == Action.DPAD_UP:
                self.player.seek(60)
                self.update_hud()
            elif action == Action.OK_SHORT:
                self.toggle_pause()
            elif action == Action.OK_LONG:
                self.open_tracks()
            return True
        index = self.action_buttons.index(focus)
        if action == Action.DPAD_LEFT:
            self.action_buttons[max(0, index - 1)].grab_focus()
        elif action == Action.DPAD_RIGHT:
            self.action_buttons[min(len(self.action_buttons) - 1, index + 1)].grab_focus()
        elif action == Action.DPAD_UP:
            self.seekbar.grab_focus()
        elif action == Action.OK_SHORT:
            focus.emit("clicked")
        return True

    def open_tracks(self, kinds: tuple[str, ...] = ("audio", "sub")) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        first = None

        def heading(text: str) -> None:
            body.append(Gtk.Label(label=text, xalign=0, css_classes=["group-title"]))

        def item(text: str, callback: Callable[[Gtk.Button], None]) -> Gtk.Button:
            nonlocal first
            button = Gtk.Button(label=text, css_classes=["menu-item"])
            child = button.get_child()
            if isinstance(child, Gtk.Label):
                child.set_xalign(0)
            button.connect("clicked", callback)
            body.append(button)
            first = first or button
            return button

        for kind, title in (("audio", "Audio"), ("sub", "Subtitles")):
            if kind not in kinds:
                continue
            heading(title)
            tracks: list[tuple[int | str, str, bool]] = self.player.tracks(kind)
            if kind == "sub":
                tracks.insert(0, ("no", "Off", not any(selected for _, _, selected in tracks)))
            if not tracks:
                body.append(Gtk.Label(label="No tracks available", xalign=0))
            for track_id, name, selected in tracks:
                item(f"✓ {name}" if selected else name,
                     lambda button, kind=kind, track_id=track_id:
                     self.choose_track(button, kind, track_id))
        if "sub" in kinds:
            heading("Online and local subtitles")
            if self.external is None:
                body.append(Gtk.Label(label="Searching your subtitle addons…", xalign=0,
                                      css_classes=["dialog-message"]))
            elif not self.external:
                body.append(Gtk.Label(
                    label="None found. Install a subtitles addon (e.g. OpenSubtitles v3) or "
                          "put .srt files in ~/Subtitles or Downloads.",
                    xalign=0, wrap=True, css_classes=["dialog-message"]))
            for subtitle in (self.external or [])[:40]:
                item(subtitle.label, lambda button, subtitle=subtitle:
                     self.choose_external(button, subtitle))
            embedded = [track for track in self.player.tracks("sub")]
            if embedded:
                heading("Second subtitle (top of the screen)")
                for track_id, name in [("no", "Off"), *[(tid, label) for tid, label, _ in embedded]]:
                    item(name, lambda button, track_id=track_id:
                         self.choose_secondary(button, track_id))
        scroll = Gtk.ScrolledWindow(propagate_natural_height=True, max_content_height=560,
                                    min_content_width=520)
        scroll.set_child(Gtk.Viewport(child=body, scroll_to_focus=True))
        anchor = self.action_buttons[1 if kinds == ("audio",) else 2] \
            if self.hud_visible and len(kinds) == 1 else self
        if first is not None:
            self.show_menu(anchor, scroll, first)

    def choose_track(self, button: Gtk.Button, kind: str, track_id: int | str) -> None:
        self.player.select_track(kind, track_id)
        self.explicit_tracks[kind] = track_id
        if kind == "sub":
            self.subtitle_ticket += 1
            self.external_track = None
        button.get_ancestor(Gtk.Popover).popdown()
        if kind == "sub" and self.subtitle_chosen is not None:
            lang = "off" if track_id == "no" else next(
                (language(track.get("lang")) for track in self.player.track_info("sub")
                 if track.get("id") == track_id), "")
            if lang:
                self.subtitle_chosen(lang)

    def choose_external(self, button: Gtk.Button, subtitle: ExternalSubtitle) -> None:
        button.get_ancestor(Gtk.Popover).popdown()
        if self.load_subtitle is not None:
            self.show_osd(f"Loading {subtitle.label}…", persist=True)
            self.request_external_subtitle(subtitle)
        if self.subtitle_chosen is not None and subtitle.lang:
            self.subtitle_chosen(subtitle.lang)

    def choose_secondary(self, button: Gtk.Button, track_id: int | str) -> None:
        self.player.set_secondary(track_id)
        self.explicit_secondary = track_id
        button.get_ancestor(Gtk.Popover).popdown()

    # -- external subtitles -------------------------------------------------- #

    def set_external(self, subtitles: list[ExternalSubtitle]) -> None:
        if self.closed:
            return
        self.external = subtitles
        self.auto_subtitles()

    def request_external_subtitle(self, subtitle: ExternalSubtitle) -> None:
        if self.load_subtitle is not None:
            self.subtitle_ticket += 1
            self.load_subtitle(subtitle, self.subtitle_ticket)

    def subtitle_loaded(self, path: str, subtitle: ExternalSubtitle) -> None:
        if self.closed:
            return
        try:
            self.player.add_subtitle(path, subtitle.label, subtitle.lang)
        except Exception:
            self.subtitle_failed(subtitle)
            return
        self.external_track = (path, subtitle)
        self.explicit_tracks.pop("sub", None)
        self.show_osd(f"Subtitles: {subtitle.label}")

    def restore_tracks(self) -> None:
        self.auto_subtitle_done = False
        if "sub" not in self.explicit_tracks and self.external_track is None:
            self.auto_subtitles()
        for kind, track_id in self.explicit_tracks.items():
            if track_id == "no" or any(entry[0] == track_id for entry in self.player.tracks(kind)):
                self.player.select_track(kind, track_id)
        if self.external_track is not None:
            self.subtitle_loaded(*self.external_track)
        if self.explicit_secondary is not None:
            self.player.set_secondary(self.explicit_secondary)

    def subtitle_failed(self, subtitle: ExternalSubtitle) -> None:
        if not self.closed:
            self.show_osd(f"Couldn't load subtitles from {subtitle.source}.")

    def auto_subtitles(self) -> None:
        """Once the file and the online list are both in: load the best online subtitle when
        the file has none in a preferred language, and set the second line."""
        if (self.auto_subtitle_done or not self.started or self.external is None
                or self.subtitles_off):
            return
        self.auto_subtitle_done = True
        wanted = [code for code in str(self.play_options.get("slang", "")).split(",") if code]
        embedded = {language(track.get("lang")) for track in self.player.track_info("sub")}
        if (self.subtitle_prefs.auto and wanted and self.load_subtitle is not None
                and not embedded & {language(code) for code in wanted}):
            choice = best(self.external, wanted, self.subtitle_prefs)
            if choice is not None:
                self.request_external_subtitle(choice)
        secondary = self.subtitle_prefs.secondary
        if secondary:
            track = next((track for track in self.player.track_info("sub")
                          if language(track.get("lang")) == secondary), None)
            if track is not None:
                self.player.set_secondary(track["id"])

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        for name in ("progress_timer", "osd_timer", "countdown_timer", "hud_timer",
                     "clock_timer"):
            self.clear_timer(name)
        if self.awake and self.keep_awake is not None:
            self.awake = False
            self.keep_awake(False)
        try:
            if not self.ended:
                self.send_scrobble("stop", self.snapshot())
        finally:
            self.player.shutdown()

    # -- Options: speed and sync offsets (remembered per series) ------------- #

    def apply_series(self) -> None:
        self.player.set_speed(self.series.speed)
        self.player.set_delays(self.series.audio_delay_ms + self.audio_offset_ms,
                               self.series.sub_delay_ms)

    def change_series(self, updated: SeriesPrefs) -> None:
        self.series = updated
        self.apply_series()
        if self.series_changed is not None:
            self.series_changed(updated)
        self.refresh_options()

    def open_options(self) -> None:
        from .tv import dialog_button, menu_list

        self.speed_button = dialog_button("", lambda: self.change_series(
            self.series.next_speed()), menu=True)
        rows: list[Gtk.Widget] = [self.speed_button]
        self.delay_labels: dict[str, Gtk.Label] = {}
        for name, heading in (("audio_delay_ms", "Audio sync"), ("sub_delay_ms", "Subtitle sync")):
            row = Gtk.Box(spacing=12)
            value = Gtk.Label(xalign=0, hexpand=True, css_classes=["dialog-message"])
            self.delay_labels[name] = value
            row.append(value)
            for text, steps in (("−100 ms", -1), ("+100 ms", 1)):
                row.append(dialog_button(text, lambda name=name, steps=steps: self.change_series(
                    self.series.shifted(name, steps))))
            rows.append(row)
        rows.append(dialog_button("Reset speed and sync", lambda: self.change_series(
            SeriesPrefs()), menu=True))
        if self.request.type == "series":
            self.skip_mode_button = dialog_button("", self.cycle_series_skip, menu=True)
            rows.append(self.skip_mode_button)
        rows.append(dialog_button("Hide playback info" if self.info.get_visible()
                                  else "Show playback info", self.toggle_info, menu=True))
        self.refresh_options()
        self.show_menu(self.options_button, menu_list(rows), self.speed_button)

    def cycle_series_skip(self) -> None:
        """This series: profile default → Button → Automatic → Off → default."""
        order: list[str | None] = [None, *SKIP_MODES]
        self.skip_series = order[(order.index(self.skip_series) + 1) % len(order)]
        if self.skip_series_changed is not None:
            self.skip_series_changed(self.skip_series)
        self.refresh_options()

    def refresh_options(self) -> None:
        if not hasattr(self, "speed_button"):
            return
        if hasattr(self, "skip_mode_button"):
            mode = self.skip_series or f"Default ({self.skip_prefs.mode})"
            self.skip_mode_button.set_label(f"Skip intros in this series · {mode}")
        self.speed_button.set_label(f"Speed · {speed_label(self.series.speed)}")
        for name, heading in (("audio_delay_ms", "Audio sync"), ("sub_delay_ms", "Subtitle sync")):
            self.delay_labels[name].set_label(f"{heading} · {delay_label(getattr(self.series, name))}")

    def toggle_info(self) -> None:
        visible = not self.info.get_visible()
        self.info.set_visible(visible)
        if visible:
            self.update_info()
            if not self.clock_timer:
                self.clock_timer = GLib.timeout_add(500, self.clock)
        if hasattr(self, "speed_button"):
            popover = self.speed_button.get_ancestor(Gtk.Popover)
            if popover is not None:
                popover.popdown()

    def update_info(self) -> None:
        rows = playback_lines(self.player.get_stream_info(), self.provider)
        for index, (name, value) in enumerate(rows):
            label = self.info_labels.get(name)
            if label is None:
                row_count = (len(rows) + 1) // 2
                column = (index // row_count) * 2
                row = index % row_count
                self.info.attach(Gtk.Label(label=name, xalign=0, css_classes=["secondary"]),
                                 column, row, 1, 1)
                label = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=26)
                self.info.attach(label, column + 1, row, 1, 1)
                self.info_labels[name] = label
            label.set_label(value)
