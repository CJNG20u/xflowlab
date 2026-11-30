"""The audio-only libmpv instance. Commands run on a dedicated serial worker."""
from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from math import isfinite
from threading import Lock
from time import monotonic, sleep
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
        self.lock = Lock()
        self.playlist_id: int | None = None
        self.started_id: int | None = None

    def post(self, key: str, value: object = None, *, generation: int | None = None) -> None:
        generation = self.generation if generation is None else generation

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
        engine.event_callback("start-file")(self.started)
        engine.event_callback("file-loaded")(self.loaded)
        engine.event_callback("end-file")(self.ended)
        self.mpv = engine
        return engine

    def started(self, event: mpv.MpvEvent) -> None:
        with self.lock:
            entry = getattr(event.data, "playlist_entry_id", None)
            self.started_id = entry if entry == self.playlist_id else None

    def loaded(self, _event: mpv.MpvEvent) -> None:
        with self.lock:
            if self.started_id is not None and self.started_id == self.playlist_id:
                self.post("loaded", generation=self.generation)

    def changed(self, name: str, value: Any) -> None:
        with self.lock:
            if self.started_id is None or self.started_id != self.playlist_id:
                return
            if name == "time-pos" and isinstance(value, (int, float)) and isfinite(value):
                bucket = int(value * 4)
                if bucket == self.last_second:
                    return
                self.last_second = bucket
            self.post(name, value, generation=self.generation)

    def ended(self, event: mpv.MpvEvent) -> None:
        import mpv

        data = event.data
        with self.lock:
            if self.playlist_id is None or getattr(data, "playlist_entry_id", None) != self.playlist_id:
                return
            self.playlist_id = self.started_id = None
            if data.reason == mpv.MpvEventEndFile.EOF:
                self.post("ended", generation=self.generation)
            elif data.reason == mpv.MpvEventEndFile.ERROR:
                self.post("failed", generation=self.generation)

    def load(self, generation: int, url: str, position: float, volume: float, muted: bool) -> None:
        def job() -> None:
            with self.lock:
                self.generation = generation
                self.playlist_id = self.started_id = None
                self.last_second = -1
            try:
                engine = self.mpv or self.create()
                with self.lock:
                    engine.volume = volume
                    engine.mute = muted
                    engine.pause = False
                    if position > 0:
                        engine.loadfile(url, start=f"{position:.3f}")
                    else:
                        engine.play(url)
                    playlist = engine.playlist
                    if not playlist or not isinstance(playlist[0].get("id"), int):
                        raise RuntimeError("No libmpv playlist ID.")
                    self.playlist_id = playlist[0]["id"]
            except Exception:
                log.warning("The music audio engine could not open a track")
                self.post("failed", generation=generation)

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
            with self.lock:
                self.generation = generation
                self.playlist_id = self.started_id = None
            engine = self.mpv
            if engine is not None:
                try:
                    engine.command("stop")
                    until = monotonic() + 1
                    while not engine.idle_active and monotonic() < until:
                        sleep(.01)
                    if not engine.idle_active:
                        engine.terminate()
                        self.mpv = None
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
