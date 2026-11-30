"""Playback pipeline from the stream picker through libmpv session teardown."""
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from concurrent.futures import Future

from gi.repository import Adw, GLib, Gtk

from .. import local_source, parental
from ..addons import AddonResult
from ..av_settings import HWDEC_SETTING, SETTING as AV_SETTING, AVPrefs, hwdec_mode, mpv_options
from ..db import ProfileData, Progress
from ..external_subtitles import (
    SERIES_SETTING as SUBS_SERIES_SETTING, SETTING as SUBS_SETTING, ExternalSubtitle,
    SubtitlePrefs, local_files, parse_addon,
)
from ..playback_prefs import (
    SERIES_SETTING, SETTING as PLAYBACK_SETTING, PlaybackPrefs, SeriesPrefs, recall_series,
    remember_series,
)
from ..skip_segments import (
    MODES as SKIP_MODES, SERIES_SETTING as SKIP_SERIES_SETTING, SETTING as SKIP_SETTING,
    MediaId, SkipPrefs,
)
from ..stream_selector import MEMORY_SETTING, SETTING as SMART_SETTING, StreamPrefs, recall, remember
from ..subtitles import SETTING as SUBTITLE_SETTING, SubtitleStyle
from ..trakt import list_progress, merge_progress
from ..views.auto_pick import AutoPick, candidate
from ..views.common import title
from ..views.details import Playback, episode_number
from ..views.home import resumable
from ..views.playback import PlaybackView
from ..views.settings import subtitle_scale
from ..views.streams import Stream, StreamsView

log = logging.getLogger("src.window")


class PlaybackController:
    def request_playback(self, request: Playback, preferred_addon: int | None = None) -> None:
        profile, details = self.active_profile, self.details
        if profile is None or details is None:
            return
        if not parental.visible(details.meta):
            self.notify("This title is above this profile's age limit.")
            return
        auto_addon = preferred_addon
        generation = 0

        def load() -> None:
            nonlocal generation
            generation += 1
            attempt = generation
            if attempt > 1:
                auto.cancel()  # Retry is a manual choice
            view.reset()

            def current() -> bool:
                return (not self.closed and self.active_profile is profile
                        and self.streams is view and generation == attempt)

            def result_ready(result: AddonResult) -> bool:
                nonlocal auto_addon
                if not current():
                    return GLib.SOURCE_REMOVE
                view.add_result(result)
                auto.update()
                automatic = auto.prefs is not None and auto.prefs.automatic
                if result.addon.id == auto_addon and not automatic:
                    auto_addon = None
                    playable = (Stream.parse(data) for data in (result.data or []))
                    stream = next((stream for stream in playable if not stream.unavailable), None)
                    if stream is not None and self.section() == "Streams":
                        play(stream, result.addon.id)
                return GLib.SOURCE_REMOVE

            def query() -> None:
                for result in self.addon_client.query(profile.list_addons(), "stream",
                                                      request.type, request.video_id, refresh=attempt > 1):
                    GLib.idle_add(result_ready, result)

            def answered(_: object = None) -> None:
                view.finish()
                auto.finished()

            self.submit_browse(profile, current, query, answered,
                               lambda error: (view.finish(error), auto.finished()))

        def play(stream: Stream, addon_id: int, automatic: bool = False) -> None:
            nonlocal auto_addon
            auto_addon = None
            if not automatic:
                auto.cancel()
            entry = view.entry_for(stream)

            def started() -> None:
                # Remember the source that actually played, for this movie or series.
                if entry is None:
                    return
                chosen = candidate(entry)

                def store() -> None:
                    profile.set_setting(MEMORY_SETTING, remember(
                        profile.get_setting(MEMORY_SETTING), request.type, request.meta_id,
                        chosen, stream.lines[0]))

                self.worker.submit(store)

            self.start_playback(profile, view, request, stream, addon_id, started=started,
                                failed=(lambda _reason: auto.failed()) if automatic else None)

        heading = f"Streams · {title(details.meta)}"
        episode_line = ""
        for season, videos in details.seasons.items():
            episode = next((video for video in videos if video["id"] == request.video_id), None)
            if episode is not None:
                number = episode_number(episode, "episode")
                heading += f" · S{season:02d}E{number:02d}"
                episode_line = f"S{season:02d}E{number:02d}"
                name = str(episode.get("title") or episode.get("name") or "").strip()
                if name:
                    episode_line += f" · {name}"
                break

        def chip_changed(name: str) -> None:
            self.stream_chip = name
            self.worker.submit(lambda: profile.set_setting("stream_chip", name))

        view = StreamsView(heading, play, load, self.handle_back,
                           lambda: self.content_ready("Streams"), meta=details.meta,
                           images=self.images, episode=episode_line, chip=self.stream_chip,
                           chip_changed=chip_changed)
        auto = AutoPick(view, lambda entry: play(entry.stream, entry.addon_id, True))
        if self.auto_pick is not None:
            self.auto_pick.cancel()
        self.auto_pick = auto
        self.submit_browse(
            profile, lambda: self.streams is view and self.active_profile is profile,
            lambda: (StreamPrefs.load(profile.get_setting(SMART_SETTING)),
                     recall(profile.get_setting(MEMORY_SETTING), request.type, request.meta_id)),
            lambda result: auto.configure(*result), self.notify)
        self.streams = view
        self.last_focus.pop("Streams", None)
        page = Adw.NavigationPage.new(view, "Streams")
        page.set_tag("Streams")
        self.nav.push(page)
        load()

    def start_playback(self, profile: ProfileData, origin: StreamsView, request: Playback,
                       stream: Stream, addon_id: int, *,
                       started: Callable[[], None] | None = None,
                       failed: Callable[[str], bool] | None = None) -> None:
        """``failed`` returns True when it has started another stream (Smart Playback)."""
        if self.pending_playback is not None or self.section() != "Streams":
            return
        ticket = self.pending_playback = object()
        origin.failure.set_visible(False)

        local = self.local
        account = self.local_config.jellyfin.copy()
        jellyfin_id = request.video_id if request.type == "series" else request.meta_id
        reporting = (local is not None and bool(account)
                     and jellyfin_id.startswith(local_source.PREFIX_JELLYFIN)
                     and f"Authorization: {local.jf_auth(account)}" in stream.headers)
        remote_progress = (local_source.jellyfin_progress(self.details.meta)
                           if reporting and self.details is not None else [])
        session_started = False
        last_report = 0.0

        def report(event: str, item: Progress) -> None:
            nonlocal session_started, last_report
            if not reporting or local is None:
                return
            if event == "progress" and (not session_started or time.monotonic() - last_report < 15):
                return
            if event == "start":
                event = "resume" if session_started else "start"
                session_started = True
            last_report = time.monotonic()
            local.report_ordered(event, item.type, jellyfin_id, item.position_s, account,
                                 stream.jellyfin)

        def options() -> tuple[float, bool, str, str, float, bool, dict[str, str], str,
                               PlaybackPrefs, SeriesPrefs, SkipPrefs, str | None,
                               SubtitlePrefs, str, AVPrefs]:
            items = [item for item in merge_progress(list_progress(profile), remote_progress)
                     if (item.type, item.meta_id) == (request.type, request.meta_id)
                     and (request.type == "movie" or item.video_id == request.video_id)]
            item = next(iter(items), None)
            prefs = PlaybackPrefs.load(profile.get_setting(PLAYBACK_SETTING))
            position = request.position_s if item is None else (
                item.position_s if resumable(item) else 0)
            if prefs.resume == "Start over":
                position = 0
            series = (recall_series(profile.get_setting(SERIES_SETTING), request.meta_id)
                      if request.type == "series" else SeriesPrefs())
            return (position, bool(item and item.watched),
                    str(profile.get_setting("alang", "") or ""),
                    str(profile.get_setting("slang", "") or ""),
                    subtitle_scale(profile),
                    bool(profile.get_setting("next_episode", True)),
                    SubtitleStyle.load(profile.get_setting(SUBTITLE_SETTING)).mpv_options(),
                    hwdec_mode(profile.get_setting(HWDEC_SETTING, "auto")),
                    prefs, series, SkipPrefs.load(profile.get_setting(SKIP_SETTING)),
                    (profile.get_setting(SKIP_SERIES_SETTING) or {}).get(request.meta_id)
                    if request.type == "series" and isinstance(
                        profile.get_setting(SKIP_SERIES_SETTING), dict) else None,
                    SubtitlePrefs.load(profile.get_setting(SUBS_SETTING)),
                    str((profile.get_setting(SUBS_SERIES_SETTING) or {}).get(request.meta_id, ""))
                    if request.type == "series" and isinstance(
                        profile.get_setting(SUBS_SERIES_SETTING), dict) else "",
                    AVPrefs.load(profile.get_setting(AV_SETTING)))

        def save(progress: Progress) -> None:
            def store() -> None:
                try:
                    profile.put_progress(progress)
                except Exception:
                    log.exception("Could not save playback progress")

            if self.details is not None:
                self.details.record_progress(progress)
            self.worker.submit(store)
            report("progress", progress)

        def fail(reason: str) -> None:
            self.stop_playback()
            if failed is not None and failed(reason):
                self.notify("That stream didn't play. Trying the next best match…")
                return
            origin.show_failure(reason)
            self.notify(f"Playback failed. {reason}")

        def begin(settings: tuple[float, bool, str, str, float, bool, dict[str, str], str,
                                  PlaybackPrefs, SeriesPrefs, SkipPrefs, str | None,
                                  SubtitlePrefs, str, AVPrefs]) -> None:
            self.pending_playback = None
            (position, watched, alang, slang, sub_scale, next_enabled, sub_options,
             hwdec_choice, prefs, series, skip, skip_series, sub_prefs, series_sub,
             av) = settings
            av_options = mpv_options(av, hwdec_choice)
            hwdec = av_options.pop("hwdec")
            # The language last picked for this series goes first; "off" keeps them off.
            if series_sub and series_sub != "off":
                slang = ",".join(dict.fromkeys([series_sub, *[
                    code for code in slang.split(",") if code.strip()]]))
            next_id = self.details.next_episode(request.video_id) if self.details else None

            def play_episode(video_id: str, automatic: bool = False) -> None:
                self.autoplay_chain = self.autoplay_chain + 1 if automatic else 0
                self.stop_playback()
                if self.section() == "Streams":
                    self.nav.pop()
                self.request_playback(Playback(request.type, request.meta_id, video_id, 0),
                                      preferred_addon=addon_id)

            def advance(automatic: bool = False) -> None:
                if next_id is not None:
                    play_episode(next_id, automatic)

            def series_changed(updated: SeriesPrefs) -> None:
                if request.type != "series":
                    return  # movies: only for this viewing
                self.worker.submit(lambda: profile.set_setting(SERIES_SETTING, remember_series(
                    profile.get_setting(SERIES_SETTING), request.meta_id, updated)))

            def skip_series_changed(mode: str | None) -> None:
                def store() -> None:
                    stored = profile.get_setting(SKIP_SERIES_SETTING)
                    modes = dict(stored) if isinstance(stored, dict) else {}
                    modes.pop(request.meta_id, None)
                    if mode in SKIP_MODES:
                        modes[request.meta_id] = mode
                    profile.set_setting(SKIP_SERIES_SETTING, modes)

                self.worker.submit(store)

            def subtitle_chosen(lang: str) -> None:
                if request.type != "series":
                    return

                def store() -> None:
                    stored = profile.get_setting(SUBS_SERIES_SETTING)
                    chosen = dict(stored) if isinstance(stored, dict) else {}
                    chosen.pop(request.meta_id, None)
                    chosen[request.meta_id] = lang
                    while len(chosen) > 200:
                        chosen.pop(next(iter(chosen)))
                    profile.set_setting(SUBS_SERIES_SETTING, chosen)

                self.worker.submit(store)

            def load_subtitle(subtitle: ExternalSubtitle) -> None:
                def done(future: Future) -> bool:
                    if self.playback is view:
                        if future.exception() is None:
                            view.subtitle_loaded(future.result(), subtitle)
                        else:
                            log.info("Subtitle download failed (%s)",
                                     type(future.exception()).__name__)
                            view.subtitle_failed(subtitle)
                    return GLib.SOURCE_REMOVE

                self.browse_worker.submit(self.subtitle_cache.fetch, subtitle).add_done_callback(
                    lambda future: GLib.idle_add(done, future))

            details = self.details
            episodes: list[tuple[str, str]] = []
            heading = title(details.meta) if details is not None else ""
            subheading = ""
            if details is not None:
                for season, videos in details.seasons.items():
                    for video in videos:
                        number = episode_number(video, "episode")
                        name = str(video.get("title") or video.get("name") or "").strip()
                        code = f"S{season:02d}E{number:02d}"
                        episodes.append((video["id"], f"{code} · {name}" if name else code))
                        if video["id"] == request.video_id:
                            subheading = episodes[-1][1]

            try:
                view = PlaybackView(request, save, fail,
                                    advance if next_enabled and next_id else None,
                                    self.show_popover,
                                    lambda event, item: (self.trakt.event(profile, event,
                                                                          item),
                                                         report(event, item),
                                                         self.simkl_event(profile, event, item)),
                                    heading=heading, subheading=subheading,
                                    episodes=episodes if request.type == "series" else None,
                                    play_episode=play_episode, switch_stream=self.stop_playback,
                                    started=started, prefs=prefs, series=series,
                                    series_changed=series_changed, chain=self.autoplay_chain,
                                    keep_awake=self.keep_awake, skip=skip,
                                    skip_series=skip_series,
                                    skip_series_changed=skip_series_changed,
                                    subtitle_prefs=sub_prefs, load_subtitle=load_subtitle,
                                    subtitle_chosen=subtitle_chosen,
                                    provider=next((entry.addon_name for entry in
                                                   origin.entries.values()
                                                   if entry.stream is stream), ""),
                                    audio_offset_ms=av.audio_delay_ms,
                                    match_refresh=self.match_refresh if av.match_refresh
                                    and self.afr.available() else None)
                self.playback = view
                self.player_stop = self.stop_playback
                self.mpv_version = view.player.mpv_version()
                page = Adw.NavigationPage.new(view, "Playback")
                page.set_tag("Playback")
                page.add_css_class("playback-page")
                self.nav.push(page)
                view.start(stream, position, watched, alang, slang, sub_scale,
                           sub_options=sub_options, hwdec=hwdec, forced_only=sub_prefs.forced,
                           subtitles_off=series_sub == "off", options=av_options)
                addons_snapshot = profile.list_addons

                def find_subtitles() -> list[ExternalSubtitle]:
                    found: list[ExternalSubtitle] = []
                    for result in self.addon_client.query(addons_snapshot(), "subtitles",
                                                          request.type, request.video_id):
                        if result.error is None:
                            found.extend(parse_addon(result.name, result.data))
                    return found + local_files()

                def subtitles_ready(future: Future) -> bool:
                    if self.playback is view:
                        view.set_external(future.result() if future.exception() is None else [])
                    return GLib.SOURCE_REMOVE

                self.browse_worker.submit(find_subtitles).add_done_callback(
                    lambda future: GLib.idle_add(subtitles_ready, future))
                if skip.online and skip.for_series(skip_series).mode != "Off":
                    media = MediaId(request.type, request.meta_id, request.video_id)

                    def segments_ready(future: Future) -> bool:
                        if self.playback is view and future.exception() is None:
                            view.set_online_segments(future.result())
                        return GLib.SOURCE_REMOVE

                    self.browse_worker.submit(self.skip_provider.lookup, media).add_done_callback(
                        lambda future: GLib.idle_add(segments_ready, future))
            except Exception:
                log.exception("Could not start playback")
                fail("Could not open this stream on the local player.")

        def ready(future: Future) -> bool:
            if (self.closed or self.pending_playback is not ticket
                    or self.active_profile is not profile or self.streams is not origin):
                return GLib.SOURCE_REMOVE
            try:
                settings = future.result()
            except Exception:
                self.pending_playback = None
                log.exception("Could not load playback preferences")
                fail("Could not load playback preferences.")
            else:
                begin(settings)
            return GLib.SOURCE_REMOVE

        self.worker.submit(options).add_done_callback(lambda future: GLib.idle_add(ready, future))

    def keep_awake(self, on: bool) -> None:
        """Stop the screen from dimming, locking or the PC suspending while a video plays."""
        app = self.get_application()
        if app is None:
            return
        if on and not self.inhibit_cookie:
            flags = Gtk.ApplicationInhibitFlags.IDLE | Gtk.ApplicationInhibitFlags.SUSPEND
            self.inhibit_cookie = app.inhibit(self, flags, "Playing a video")
        elif not on and self.inhibit_cookie:
            app.uninhibit(self.inhibit_cookie)
            self.inhibit_cookie = 0

    def match_refresh(self, fps: float | None) -> None:
        """Match the display showing playback, then restore on the same worker."""
        view = self.playback
        if not fps or view is None:
            return
        surface = self.get_surface()
        monitor = surface.get_display().get_monitor_at_surface(surface) if surface else None
        connector = (monitor.get_connector() or "") if monitor is not None else ""
        self.afr_requested = True

        def done(future: Future) -> bool:
            if self.playback is view:
                label = future.result() if future.exception() is None else None
                view.show_osd(f"Display: {label}" if label else
                              "No verified refresh-rate match for this display.")
            return GLib.SOURCE_REMOVE

        self.display_worker.submit(self.afr.match, fps, connector).add_done_callback(
            lambda future: GLib.idle_add(done, future))

    def play_trailer(self, yt_id: str, heading: str) -> None:
        """Play a YouTube trailer in the player; nothing is saved to progress or Trakt."""
        if not yt_id or self.playback is not None or self.pending_playback is not None:
            return
        if self.details is not None and not parental.visible(self.details.meta):
            self.notify("This title is above this profile's age limit.")
            return
        stream = Stream.parse({"ytId": yt_id, "title": "Trailer"})
        if stream.unavailable:
            self.notify(stream.unavailable)
            return

        def fail(reason: str) -> None:
            self.stop_playback()
            self.notify(f"The trailer didn't play. {reason}")

        try:
            view = PlaybackView(Playback("movie", f"trailer:{yt_id}", f"trailer:{yt_id}", 0),
                                lambda _progress: None, fail, None, self.show_popover, None,
                                heading=heading, subheading="Trailer",
                                keep_awake=self.keep_awake)
            self.playback = view
            self.player_stop = self.stop_playback
            page = Adw.NavigationPage.new(view, "Playback")
            page.set_tag("Playback")
            page.add_css_class("playback-page")
            self.nav.push(page)
            view.start(stream, 0, False, "", "")
        except Exception:
            log.exception("Could not start the trailer")
            fail("Could not open it on the local player.")

    def stop_playback(self) -> None:
        if self.afr_requested:
            self.afr_requested = False
            self.display_worker.submit(self.afr.restore)  # back to the desktop's own mode
        view, self.playback = self.playback, None
        self.player_stop = None
        if view is not None:
            self.close_popover()
            try:
                view.close()
            except Exception:
                log.exception("Could not close playback")
            if self.section() == "Playback":
                self.nav.pop()
            if not self.closed and view.last_sample is not None:
                self.refresh_continue_watching()
