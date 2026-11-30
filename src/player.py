"""libmpv video player embedded in a ``Gtk.GLArea`` via mpv's render API.

mpv never opens its own window (``vo=libmpv``); instead GTK hands us a GL
framebuffer on every ``render`` signal and mpv draws the frame into it. That
keeps the video a normal widget we can overlay OSD/browser panels on top of.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
import re
from collections.abc import Callable
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject, Gtk  # noqa: E402

import mpv  # noqa: E402

log = logging.getLogger(__name__)

GL_DRAW_FRAMEBUFFER_BINDING = 0x8CA6


# --------------------------------------------------------------------------- #
# GL symbol lookup: GTK4 uses EGL on Wayland (and on X11 by default); fall back
# to GLX for older X11 setups.
# --------------------------------------------------------------------------- #

def _load_proc_address() -> Callable[[bytes], int | None]:
    for name, fn_name in (("EGL", "eglGetProcAddress"), ("GL", "glXGetProcAddress")):
        path = ctypes.util.find_library(name)
        if not path:
            continue
        try:
            lib = ctypes.CDLL(path)
            fn = getattr(lib, fn_name)
        except (OSError, AttributeError):
            continue
        fn.restype = ctypes.c_void_p
        fn.argtypes = [ctypes.c_char_p]
        log.debug("GL proc address via %s (%s)", fn_name, path)
        return fn
    raise RuntimeError("Neither libEGL nor libGL found — cannot embed mpv")


_get_proc = _load_proc_address()


def _mpv_get_proc_address(_ctx: object, name: bytes) -> int:
    return _get_proc(name) or 0


_glGetIntegerv = ctypes.CFUNCTYPE(None, ctypes.c_uint, ctypes.POINTER(ctypes.c_int))(
    _get_proc(b"glGetIntegerv"))


class Player(Gtk.GLArea):
    """Video widget. Signals: ``playback-started``, ``playback-error(str)``, ``eof``."""

    __gsignals__ = {
        "playback-started": (GObject.SignalFlags.RUN_FIRST, None, ()),
        "playback-error": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        "eof": (GObject.SignalFlags.RUN_FIRST, None, ()),
        # A stream's codec has no working decoder (e.g. H.264 on Fedora's ffmpeg-free).
        "codec-missing": (GObject.SignalFlags.RUN_FIRST, None, (str,)),
        # Waiting for the network: percent filled (0–100), or -1 when playback continues.
        "buffering": (GObject.SignalFlags.RUN_FIRST, None, (int,)),
    }

    def __init__(self) -> None:
        super().__init__()
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_auto_render(False)  # we redraw only when mpv says a frame is ready
        self.set_has_depth_buffer(False)
        self.set_has_stencil_buffer(False)
        self.set_can_focus(False)  # D-pad focus belongs to the UI overlays

        self.mpv = mpv.MPV(
            vo="libmpv",
            # "copy" hwdec decodes on the GPU but hands mpv normal frames, so it doesn't
            # depend on zero-copy GL interop (VAAPI/dmabuf into GTK's context), which
            # can give black video with working audio. XLAB_HWDEC overrides (e.g. "no").
            hwdec=os.environ.get("XLAB_HWDEC", "auto-copy-safe"),
            keep_open="yes",
            # Network playback defaults
            cache="yes",
            demuxer_max_bytes="64MiB",
            network_timeout=15,
            stream_lavf_o="reconnect=1,reconnect_streamed=1,reconnect_delay_max=5",
            osc="no",
            input_default_bindings="no",
            input_vo_keyboard="no",
            ytdl="no",
            log_handler=self._on_mpv_log,
            loglevel="warn",
        )
        self._ctx: mpv.MpvRenderContext | None = None
        self._proc_fn = mpv.MpvGlGetProcAddressFn(_mpv_get_proc_address)
        self.current_url: str | None = None

        self.mpv.observe_property("idle-active", self._on_idle)
        self._waiting = False
        self.mpv.observe_property("paused-for-cache", self._on_cache_pause)
        self.mpv.observe_property("cache-buffering-state", self._on_cache_state)
        # keep_open=yes parks on the last frame instead of ending the file, so the end of
        # a movie shows up as eof-reached rather than an end-file(EOF) event.
        self.mpv.observe_property("eof-reached", self._on_eof_reached)
        self.mpv.event_callback("file-loaded")(self._on_file_loaded)
        self.mpv.event_callback("end-file")(self._on_end_file)

        self.connect("realize", self._on_realize)
        self.connect("unrealize", self._on_unrealize)
        self.connect("render", self._on_render)

    # -- GL plumbing -------------------------------------------------------- #

    def _on_realize(self, _area: Gtk.GLArea) -> None:
        self.make_current()
        if self.get_error():
            log.error("GLArea error: %s", self.get_error().message)
            return
        try:
            self._ctx = mpv.MpvRenderContext(
                self.mpv, "opengl",
                opengl_init_params={"get_proc_address": self._proc_fn},
            )
        except Exception:
            log.exception("Could not initialize libmpv rendering")
            return
        # Called from an mpv thread: hop to the GTK main loop before touching GL.
        self._ctx.update_cb = lambda: GLib.idle_add(self._queue_frame)
        log.info("libmpv render context ready (GL %s)", ".".join(map(str, self.get_context().get_version())))

    def _queue_frame(self) -> bool:
        self.queue_render()
        return GLib.SOURCE_REMOVE

    def _on_unrealize(self, _area: Gtk.GLArea) -> None:
        if self._ctx is not None:
            self.make_current()
            self._ctx.free()
            self._ctx = None

    def _on_render(self, _area: Gtk.GLArea, _gl_ctx: object) -> bool:
        if self._ctx is None:
            return False
        fbo = ctypes.c_int(0)
        _glGetIntegerv(GL_DRAW_FRAMEBUFFER_BINDING, ctypes.byref(fbo))
        scale = self.get_scale_factor()
        w, h = self.get_width() * scale, self.get_height() * scale
        self._ctx.render(flip_y=True, opengl_fbo={"w": w, "h": h, "fbo": fbo.value})
        return True

    # -- mpv callbacks (mpv threads) --------------------------------------- #

    def _emit(self, name: str, *args: object) -> bool:
        self.emit(name, *args)
        return GLib.SOURCE_REMOVE

    def _on_end_file(self, event: mpv.MpvEvent) -> None:
        data = event.data
        reason = getattr(data, "reason", None)
        err = getattr(data, "error", 0)
        if reason == mpv.MpvEventEndFile.ERROR or (err and err < 0):
            msg = mpv._mpv_error_string(err).decode("utf-8", "replace") if err else "playback failed"
            GLib.idle_add(self._emit, "playback-error", msg)
        elif reason == mpv.MpvEventEndFile.EOF:
            GLib.idle_add(self._emit, "eof")

    def _on_file_loaded(self, _event: mpv.MpvEvent) -> None:
        GLib.idle_add(self._emit, "playback-started")
        GLib.timeout_add(1500, self._log_video_state)

    def _log_video_state(self) -> bool:
        vp = self._prop("video-params") or {}
        log.info("video: %sx%s codec=%s hwdec=%s renderer=%s widget=%sx%s",
                 vp.get("w"), vp.get("h"), self._prop("video-codec"), self._prop("hwdec-current"),
                 os.environ.get("GSK_RENDERER", "default"), self.get_width(), self.get_height())
        return GLib.SOURCE_REMOVE

    def _on_eof_reached(self, _name: str, value: bool) -> None:
        if value:
            GLib.idle_add(self._emit, "eof")

    def _on_cache_pause(self, _name: str, waiting: bool | None) -> None:
        self._waiting = bool(waiting)
        if not self._waiting:
            GLib.idle_add(self._emit, "buffering", -1)

    def _on_cache_state(self, _name: str, percent: int | None) -> None:
        if self._waiting and isinstance(percent, int):
            GLib.idle_add(self._emit, "buffering", max(0, min(100, percent)))

    def _on_idle(self, _name: str, idle: bool) -> None:
        if idle:
            GLib.idle_add(self._queue_frame)  # clear last frame

    _DECODER_FAIL = re.compile(r"Failed to initialize a decoder for codec '([^']+)'")

    def _on_mpv_log(self, level: str, prefix: str, text: str) -> None:
        m = self._DECODER_FAIL.search(text)
        if m:
            GLib.idle_add(self._emit, "codec-missing", m.group(1))
        log.log(logging.ERROR if level in ("fatal", "error") else logging.WARNING,
                "mpv[%s] %s", prefix, text.rstrip())

    # -- public API ---------------------------------------------------------- #

    def play(self, url: str, start: float | None = None, ytdl: bool = False, *,
             alang: str = "", slang: str = "", sub_scale: float = 1.0,
             headers: tuple[str, ...] = (), sub_options: dict[str, str] | None = None,
             forced_only: bool = False, subtitles_off: bool = False,
             options: dict[str, str] | None = None) -> None:
        """Load a stream with profile language preferences and addon request headers."""
        if self._ctx is None:
            raise RuntimeError("The video renderer could not be initialized.")
        for name, value in {**(options or {}), **(sub_options or {})}.items():
            self._set_option(name, value)
        self.mpv["ytdl"] = ytdl
        self.mpv["alang"] = [lang.strip() for lang in alang.split(",") if lang.strip()]
        self.mpv["slang"] = [lang.strip() for lang in slang.split(",") if lang.strip()]
        self.mpv["sub-scale"] = sub_scale
        if forced_only:
            # Audio already in a preferred language: show only forced (signs, foreign lines).
            self._set_option("subs-with-matching-audio", "forced")
            self._set_option("subs-fallback-forced", "yes")
        if subtitles_off:
            self._set_option("sid", "no")
        self.mpv["http-header-fields"] = list(headers)
        self.current_url = url
        self.mpv.pause = False
        if start:
            self.mpv.loadfile(url, start=f"{start:.1f}")
        else:
            self.mpv.play(url)

    # Older mpv builds use these names for the same subtitle options.
    LEGACY_OPTIONS = {"hwdec-software-fallback": "vd-lavc-software-fallback",
                      "sub-outline-color": "sub-border-color",
                      "sub-border-style": None}

    def _set_option(self, name: str, value: str) -> None:
        """Set one mpv option; a value an older mpv rejects is logged, never fatal."""
        try:
            self.mpv[name] = value
            return
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError, ValueError,
                    SystemError) as e:
            log.debug("mpv option %s=%s rejected: %s", name, value, e)
        legacy = self.LEGACY_OPTIONS.get(name)
        if legacy:
            try:
                self.mpv[legacy] = value
            except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError, ValueError,
                    SystemError) as e:
                log.debug("mpv option %s=%s rejected: %s", legacy, value, e)

    def tracks(self, kind: str) -> list[tuple[int | str, str, bool]]:
        return [(track["id"], self._track_label(kind, track["id"]),
                 bool(track.get("selected")))
                for track in self._prop("track-list") or [] if track.get("type") == kind]

    def track_info(self, kind: str) -> list[dict[str, Any]]:
        """Raw mpv track entries of one kind ("audio" / "sub")."""
        return [track for track in self._prop("track-list") or [] if track.get("type") == kind]

    def add_subtitle(self, path: str, title: str, lang: str) -> None:
        """Load an external subtitle file and switch to it."""
        self.mpv.command("sub-add", path, "select", title, lang)

    def set_secondary(self, track_id: int | str) -> None:
        """A second subtitle line (shown at the top), or "no"."""
        try:
            self.mpv._set_property("secondary-sid", track_id)
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError, ValueError,
                SystemError) as error:
            log.debug("secondary-sid rejected: %s", error)

    def set_speed(self, speed: float) -> None:
        self._set_option("speed", str(speed))

    def set_delays(self, audio_ms: int, sub_ms: int) -> None:
        """Audio/subtitle sync offsets (positive = later)."""
        self._set_option("audio-delay", f"{audio_ms / 1000:.3f}")
        self._set_option("sub-delay", f"{sub_ms / 1000:.3f}")

    def select_track(self, kind: str, track_id: int | str) -> None:
        self.mpv._set_property("aid" if kind == "audio" else "sid", track_id)

    # -- position ------------------------------------------- #

    def _prop(self, name: str) -> Any:
        try:
            return self.mpv._get_property(name)
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError):
            return None

    def time_pos(self) -> float | None:
        return self._prop("time-pos")

    def duration(self) -> float | None:
        return self._prop("duration")

    def is_paused(self) -> bool:
        return bool(self._prop("pause"))

    def seek(self, seconds: float) -> None:
        try:
            self.mpv.seek(seconds, reference="relative", precision="keyframes")
        except (SystemError, RuntimeError) as e:   # not seekable / nothing loaded
            log.debug("seek failed: %s", e)

    def set_user_agent(self, ua: str) -> None:
        try:
            self.mpv["user-agent"] = ua
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError) as e:
            log.warning("could not set user agent: %s", e)

    def apply_settings(self, hwdec: str | None = None, buffer_mb: int | None = None,
                       audio_delay_ms: int | None = None,
                       passthrough: str | None = None, audio_channels: str | None = None) -> None:
        """Change decoder / buffer / A-V sync on the fly (takes effect on the next stream
        for the buffer, immediately for the others)."""
        try:
            if hwdec:
                self.mpv["hwdec"] = os.environ.get("XLAB_HWDEC", hwdec)
            if buffer_mb:
                self.mpv["demuxer-max-bytes"] = f"{int(buffer_mb)}MiB"
                self.mpv["demuxer-readahead-secs"] = max(5, min(60, int(buffer_mb) // 4))
            if audio_delay_ms is not None:
                self.mpv["audio-delay"] = audio_delay_ms / 1000.0
            if passthrough is not None:
                # Bitstream to an AV receiver / soundbar over HDMI or S/PDIF instead of decoding.
                self.mpv["audio-spdif"] = {"off": "", "basic": "ac3,eac3,dts",
                                           "all": "ac3,eac3,dts,dts-hd,truehd"}.get(passthrough, "")
            if audio_channels is not None:
                self.mpv["audio-channels"] = "stereo" if audio_channels == "stereo" else "auto-safe"
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError) as e:
            log.warning("could not apply player settings: %s", e)

    ASPECTS = {"Auto": ("no", 0.0), "16:9": ("16:9", 0.0), "4:3": ("4:3", 0.0),
               "2.35:1": ("2.35:1", 0.0), "Fill": ("no", 1.0)}

    def set_aspect(self, mode: str) -> None:
        """Aspect override and pan-and-scan ("Fill" crops the bars away)."""
        aspect, panscan = self.ASPECTS.get(mode, self.ASPECTS["Auto"])
        try:
            self.mpv["video-aspect-override"] = aspect
            self.mpv["panscan"] = panscan
        except (mpv.ShutdownError, RuntimeError, AttributeError, TypeError) as e:
            log.warning("could not set aspect: %s", e)

    def chapters(self) -> list[tuple[float, str]]:
        """(start time, title) for every chapter of the current file."""
        result = []
        for chapter in self._prop("chapter-list") or []:
            if isinstance(chapter, dict) and isinstance(chapter.get("time"), (int, float)):
                result.append((float(chapter["time"]), str(chapter.get("title") or "")))
        return result

    def seek_absolute(self, seconds: float) -> None:
        try:
            self.mpv.seek(seconds, reference="absolute", precision="keyframes")
        except (SystemError, RuntimeError) as e:
            log.debug("seek failed: %s", e)

    def stop(self) -> None:
        self.current_url = None
        self.mpv.command("stop")

    def toggle_pause(self) -> bool:
        """Returns the new paused state."""
        self.mpv.cycle("pause")
        return bool(self.mpv.pause)

    def set_volume(self, val: float) -> float:
        val = max(0.0, min(130.0, float(val)))
        self.mpv.volume = val
        return val

    def change_volume(self, delta: float) -> float:
        return self.set_volume((self.mpv.volume or 0) + delta)

    def set_mute(self, on: bool) -> None:
        try:
            self.mpv.mute = bool(on)
        except (mpv.ShutdownError, RuntimeError, AttributeError) as e:
            log.debug("mute failed: %s", e)

    def toggle_mute(self) -> bool:
        self.mpv.cycle("mute")
        return bool(self.mpv.mute)

    def cycle_audio(self) -> str:
        self.mpv.cycle("aid")
        return self._track_label("audio", self.mpv.aid)

    def cycle_subtitles(self) -> str:
        self.mpv.cycle("sid")
        return self._track_label("sub", self.mpv.sid)

    def _track_label(self, kind: str, tid: int | str | None) -> str:
        if tid in (False, None, "no"):
            return "Off"
        for t in self.mpv.track_list or []:
            if t.get("type") == kind and t.get("id") == tid:
                parts = [t.get("lang"), t.get("title"), t.get("codec")]
                return " · ".join(str(p) for p in parts if p) or f"Track {tid}"
        return f"Track {tid}"

    def video_fps(self) -> float | None:
        return self._prop("container-fps") or self._prop("estimated-vf-fps")

    def frame_drops(self) -> int:
        return sum(value for name in ("frame-drop-count", "decoder-frame-drop-count")
                   if isinstance(value := self._prop(name), int))

    def get_stream_info(self) -> dict[str, Any]:
        """Snapshot of what is playing — safe to call any time (missing values are None)."""
        prop = self._prop

        vp = prop("video-params") or {}
        ap = prop("audio-params") or {}
        out = prop("audio-out-params") or {}
        return {
            "url": self.current_url,
            "paused": prop("pause"),
            "width": vp.get("w"),
            "height": vp.get("h"),
            "fps": prop("container-fps") or prop("estimated-vf-fps"),
            "video_codec": prop("video-codec"),
            "video_format": prop("video-format"),  # short codec name, e.g. "h264"
            "hwdec": prop("hwdec-current"),
            "audio_codec": prop("audio-codec-name"),
            "audio_channels": ap.get("channel-count"),
            "samplerate": ap.get("samplerate"),
            "video_bitrate": prop("video-bitrate"),
            "audio_bitrate": prop("audio-bitrate"),
            "cache_seconds": prop("demuxer-cache-duration"),
            "volume": prop("volume"),
            "muted": prop("mute"),
            "audio_track": self._track_label("audio", prop("aid")),
            "subtitle_track": self._track_label("sub", prop("sid")),
            "display_fps": prop("display-fps"),
            "gamma": vp.get("gamma"),  # "pq" = HDR10/Dolby Vision PQ, "hlg" = HLG
            "primaries": vp.get("primaries"),
            "audio_device": prop("audio-device"),
            "audio_out": prop("current-ao"),
            "audio_output_format": out.get("format"),
            "audio_output_channels": out.get("hr-channels") or out.get("channels"),
            "renderer_transfer": prop("options/target-trc"),
            "renderer_primaries": prop("options/target-prim"),
            "avsync": prop("avsync"),
            "mistimed": prop("mistimed-frame-count"),
            "dropped": prop("frame-drop-count"),
            "decoder_dropped": prop("decoder-frame-drop-count"),
            "cache_bytes": (prop("demuxer-cache-state") or {}).get("fw-bytes"),
            "speed": prop("speed"),
            "position": prop("time-pos"),
            "duration": prop("duration"),
        }

    def mpv_version(self) -> str:
        return str(self._prop("mpv-version") or "")

    def shutdown(self) -> None:
        self._on_unrealize(self)
        self.mpv.terminate()
