"""Album art, transport, timeline and provider lyrics on the TV."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk, Pango

from .. import layout
from ..music_library import MusicItem
from ..music_lyrics import Lyrics
from ..playback_logic import format_time
from .common import card_frame, label, picture
from .music import MusicView


class NowPlayingView(MusicView):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.add_css_class("now-playing")
        size = layout.current
        body = Gtk.Box(spacing=size.px(28))
        self.backdrop = picture(-1, -1)
        self.backdrop.set_opacity(.15)
        board = Gtk.Overlay(child=self.backdrop)
        board.add_overlay(body)
        board.set_measure_overlay(body, True)
        self.content.append(board)
        frame, self.cover_art = card_frame(size.px(300), size.px(300))
        body.append(frame)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(10), hexpand=True,
                       valign=Gtk.Align.CENTER)
        self.song = label("", "section-title")
        self.song.set_ellipsize(Pango.EllipsizeMode.END)
        self.byline = label("", "secondary")
        self.format = label("", "secondary")
        self.times = label("", "secondary")
        self.timeline = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        self.timeline.set_draw_value(False)
        self.timeline.set_focusable(True)
        self.timeline.update_property([Gtk.AccessibleProperty.LABEL], ["Seek"])
        text.append(self.song)
        text.append(self.byline)
        text.append(self.format)
        text.append(self.timeline)
        text.append(self.times)
        body.append(text)
        self.control_rows.append([self.timeline])
        self.lyrics = Lyrics()
        self.lyrics_page = 0
        self.lyrics_buttons: list[Gtk.Widget] = []
        self.lyric_text = label("", "secondary")
        self.lyric_text.set_wrap(True)
        self.lyric_text.set_visible(False)
        self.track: MusicItem | None = None
        self.oled = False
        self.seek: Callable[[float], None] = lambda _: None
        self.timeline.connect("change-value", self.seek_to)

    def seek_to(self, _scale: Gtk.Scale, _scroll: Gtk.ScrollType, value: float) -> bool:
        self.seek(value)
        return True

    def show_track(self, track: MusicItem | None, *, oled: bool) -> None:
        previous = self.track
        if (oled == self.oled and (track == previous or
                track is not None and previous is not None and track.id == previous.id
                and track.artwork == previous.artwork)):
            self.track = track
            return
        self.oled, self.track = oled, track
        self.song.set_label(track.title if track else "Queue is empty.")
        self.byline.set_label(" · ".join(filter(None, (track.artist, track.album))) if track else "")
        self.cover_art.set_paintable(None)
        self.backdrop.set_paintable(None)
        if track and (url := self.artwork(track.artwork)):
            size = layout.current
            def current() -> bool:
                return self.track == track

            self.images.show(self.cover_art, url, size.px(620), size.px(620), current=current)
            if not oled:
                self.images.show(self.backdrop, url, size.px(320), size.px(320), current=current)
        self.set_lyrics(Lyrics())

    def timing(self, position: float, duration: float, loading: bool) -> None:
        self.timeline.set_sensitive(duration > 0 and not loading)
        if self.timeline.get_adjustment().get_upper() != max(1, duration):
            self.timeline.set_range(0, max(1, duration))
        self.timeline.set_value(min(position, max(1, duration)))
        timing = "Loading audio…" if loading else f"{format_time(position)} / {format_time(duration)}"
        if self.times.get_label() != timing:
            self.times.set_label(timing)
        if self.lyrics.starts:
            line = self.lyrics.current(position)
            if self.lyric_text.get_label() != line:
                self.lyric_text.set_label(line)

    def set_lyrics(self, lyrics: Lyrics) -> None:
        self.lyrics = lyrics
        self.lyrics_page = 0
        self.update_lyrics_page(0)
        self.lyric_text.set_visible(bool(lyrics.text or lyrics.starts))

    def add_lyrics_controls(self) -> None:
        self.buttons([("Previous lines", lambda _: self.update_lyrics_page(-1)),
                      ("More lines", lambda _: self.update_lyrics_page(1))])
        self.lyrics_buttons = self.control_rows[-1]
        self.content.append(self.lyric_text)
        self.update_lyrics_page(0)

    def update_lyrics_page(self, offset: int) -> None:
        lines = self.lyrics.text.splitlines()
        last = max(0, (len(lines) - 1) // 12)
        self.lyrics_page = min(last, max(0, self.lyrics_page + offset))
        start = self.lyrics_page * 12
        self.lyric_text.set_label("\n".join(lines[start:start + 12]))
        if self.lyrics_buttons:
            self.lyrics_buttons[0].set_visible(self.lyrics_page > 0)
            self.lyrics_buttons[1].set_visible(self.lyrics_page < last)

    def show_audio_info(self, values: dict) -> None:
        params = values.get("audio-params")
        params = params if isinstance(params, dict) else {}
        rate = params.get("samplerate")
        bitrate = values.get("audio-bitrate")
        codec = values.get("audio-codec-name")
        parts = [str(codec) if codec else "",
                 f"{rate / 1000:g} kHz" if isinstance(rate, (int, float)) and rate else "",
                 f"{bitrate / 1000:.0f} kbps" if isinstance(bitrate, (int, float)) and bitrate else ""]
        self.format.set_label(" · ".join(filter(None, parts)))
