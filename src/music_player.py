"""The audio-only libmpv instance. Commands run on a dedicated serial worker."""
from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from typing import TYPE_CHECKING, Any

from gi.repository import GLib

if TYPE_CHECKING:
    import mpv

log = logging.getLogger(__name__)


class MusicPlayer:
    def __init__(self, notify: Callable[[int, str, object], None]) -> None:
        self.notify = notify
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="music-audio")
        self.mpv: mpv.MPV | None = None
        self.generation = 0
        self.closed = False
        self.last_second = -1

    def post(self, key: str, value: object = None) -> None:
        generation = self.generation

        def deliver() -> bool:
            if not self.closed and generation == self.generation:
                self.notify(generation, key, value)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(deliver)

    def create(self) -> mpv.MPV:
        import mpv

        engine = mpv.MPV(vo="null", vid="no", audio_display="no", idle="yes", ytdl="no",
                         gapless_audio="yes", cache="yes", network_timeout=12,
                         demuxer_max_bytes="12MiB", input_default_bindings="no",
                         input_vo_keyboard="no", loglevel="warn")
        for name in ("pause", "time-pos", "duration", "mute", "volume", "audio-params",
                     "audio-codec-name", "audio-bitrate"):
            engine.observe_property(name, self.changed)
        engine.event_callback("file-loaded")(lambda _event: self.post("loaded"))
        engine.event_callback("end-file")(self.ended)
        self.mpv = engine
        return engine

    def changed(self, name: str, value: Any) -> None:
        if name == "time-pos" and isinstance(value, (int, float)) and isfinite(value):
            second = int(value * 4)
            if second == self.last_second:
                return
            self.last_second = second
        self.post(name, value)

    def ended(self, event: mpv.MpvEvent) -> None:
        import mpv

        reason = getattr(event.data, "reason", None)
        if reason == mpv.MpvEventEndFile.EOF:
            self.post("ended")
        elif reason == mpv.MpvEventEndFile.ERROR:
            self.post("failed")

    def load(self, generation: int, url: str, position: float, volume: float, muted: bool) -> None:
        def job() -> None:
            self.generation = generation
            self.last_second = -1
            try:
                engine = self.mpv or self.create()
                engine.volume = volume
                engine.mute = muted
                engine.pause = False
                if position > 0:
                    engine.loadfile(url, start=f"{position:.3f}")
                else:
                    engine.play(url)
            except Exception:
                log.warning("The music audio engine could not open a track")
                self.post("failed")

        if not self.closed:
            self.worker.submit(job)

    def command(self, name: str, *args: object) -> None:
        def job() -> None:
            if self.mpv is not None:
                try:
                    self.mpv.command(name, *args)
                except Exception:
                    log.debug("Music audio command failed (%s)", name)

        if not self.closed:
            self.worker.submit(job)

    def stop(self, generation: int, after: Callable[[], None] | None = None) -> None:
        def job() -> None:
            self.generation = generation
            try:
                if self.mpv is not None:
                    self.mpv.command("stop")
            except Exception:
                log.debug("Music audio already stopped")
            if after is not None:
                GLib.idle_add(after)

        if not self.closed:
            self.worker.submit(job)

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True

        def shutdown() -> None:
            if self.mpv is not None:
                self.mpv.terminate()

        self.worker.submit(shutdown)
        self.worker.shutdown(wait=False)
