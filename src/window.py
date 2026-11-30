"""Fullscreen remote-first application shell."""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from typing import TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

from .addons import (  # noqa: E402
    TIMEOUT, TIMEOUT_SETTING, TIMEOUTS, AddonClient, AddonError, AddonResult, Json,
    configure_url, display_url, duplicate, manifest_url, stored_manifest,
)
from .app_info import VERSION, build_commit, log_path  # noqa: E402
from .db import CINEMETA, Addon, Database, Profile, ProfileData, Progress  # noqa: E402
from .home_rows import CONTINUE, SETTING, WATCHLIST, RowLayout  # noqa: E402
from .subtitles import SETTING as SUBTITLE_SETTING, SubtitleStyle, color_name  # noqa: E402
from .images import ImageLoader  # noqa: E402
from .navigation import Back, BackPolicy, next_index  # noqa: E402
from .remote_input import Action, RemoteInput  # noqa: E402
from . import layout  # noqa: E402
from .theme import THEMES, Appearance, accent_hex, themed_css, tinted_background  # noqa: E402
from .trakt import cached_snapshot, list_progress, merge_progress  # noqa: E402

from .views.common import (  # noqa: E402
    PosterCard, ScrollBody, picture, restart_animation, reveal_focus, skeleton, title,
)
from .views.details import DetailsView, Playback, episode_number  # noqa: E402
from .views.discover import DiscoverView  # noqa: E402
from .views.home import HomeView, catalog_rows, find_meta, resumable  # noqa: E402
from .views.library import LibraryView  # noqa: E402
from .views.rail import DESTINATIONS, SideRail  # noqa: E402
from .views.search import SearchView  # noqa: E402
from .views.profiles import avatar, entry_keys, grid_index, name_editor, profile_grid  # noqa: E402

from .views.playback import PlaybackView  # noqa: E402
from .views.settings import SUBTITLE_SIZES, addon_editor, subtitle_scale  # noqa: E402
from .views.streams import Stream, StreamsView  # noqa: E402
from .views.settings_hub import SettingGroup, SettingRow, SettingsHub  # noqa: E402
from .views.tv import (  # noqa: E402
    TVDialog, action_row, dialog_button, menu_list, pin_pad, qr_picture, qr_png,
)
from .views.auto_pick import AutoPick, candidate  # noqa: E402
from .library_logic import RECENT, bulk_marks  # noqa: E402
from .external_subtitles import (  # noqa: E402
    SERIES_SETTING as SUBS_SERIES_SETTING, SETTING as SUBS_SETTING, ExternalSubtitle,
    HI_MODES, NAMES as LANGUAGE_NAMES, SubtitleCache, SubtitlePrefs, language_name, local_files,
    parse_addon,
)
from . import diagnostics, sync_queue, updates  # noqa: E402
from .ambient_prefs import (  # noqa: E402
    MODES as AMBIENT_MODES, SETTING as AMBIENT_SETTING, TIMEOUTS as AMBIENT_TIMEOUTS,
    AmbientPrefs, due as ambient_due,
)
from .views.ambient import AmbientScreen  # noqa: E402
from . import parental  # noqa: E402
from .phone_setup import Changes, PhoneSetup  # noqa: E402
from . import local_source  # noqa: E402
from .metadata import (  # noqa: E402
    ARTWORK, SETTING as METADATA_SETTING, MetadataError, MetadataPrefs, TmdbClient, merge,
    valid_key,
)
from .skip_segments import (  # noqa: E402
    MODES as SKIP_MODES, SERIES_SETTING as SKIP_SERIES_SETTING, SETTING as SKIP_SETTING,
    MediaId, SkipPrefs, SkipProvider,
)
from .av_settings import (  # noqa: E402
    AUDIO_DELAYS, BOOSTS, CHANNELS, DEINTERLACE, HWDEC, HWDEC_SETTING, PASSTHROUGH, SCALING,
    SETTING as AV_SETTING, TONE_MAPPING, ZOOMS, AVPrefs, cycle, hwdec_mode, mpv_options,
)
from .display import FrameRateMatcher  # noqa: E402
from .playback_prefs import (  # noqa: E402
    SERIES_SETTING, SETTING as PLAYBACK_SETTING, PlaybackPrefs, SeriesPrefs, recall_series,
    remember_series,
)
from .stream_selector import (  # noqa: E402
    MEMORY_SETTING, SETTING as SMART_SETTING, StreamPrefs, recall, remember, size_label,
)
from .views.trakt import TraktSettings  # noqa: E402

Result = TypeVar("Result")


def sync_state(stored: object) -> str:
    data = stored if isinstance(stored, dict) else {}
    if data.get("error"):
        return f"Failed: {data['error']}"
    if data.get("last_ok"):
        return "Last synced " + str(data["last_ok"]).replace("T", " ")
    return "Not synced yet"


def addon_name(addon: Addon) -> str:
    manifest = stored_manifest(addon)
    if manifest:
        return str(manifest["name"])
    return "Cinemeta" if addon.url == CINEMETA else addon.url


# Settings and its sub-pages: drawn as the floating rounded panel on a black page, no rail.
PANEL_PAGES = ("Settings", "Addons", "Profiles", "Home rows", "Subtitles", "Trakt")
log = logging.getLogger(__name__)

DIRECTIONS = {Action.DPAD_UP: "up", Action.DPAD_DOWN: "down",
              Action.DPAD_LEFT: "left", Action.DPAD_RIGHT: "right"}
GTK_DIRECTIONS = {"up": Gtk.DirectionType.UP, "down": Gtk.DirectionType.DOWN,
                  "left": Gtk.DirectionType.LEFT, "right": Gtk.DirectionType.RIGHT}


class CinemaWindow(Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, *, enable_cec: bool = True,
                 database: Database | None = None) -> None:
        super().__init__(application=application, title="xCinemaLab")
        self.set_default_size(1280, 720)
        self.fullscreen()
        self.database = database if database is not None else Database()
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.addon_client = AddonClient()
        self.trakt = TraktSettings(self)
        self.images = ImageLoader()
        self.skip_provider = SkipProvider(self.images.directory.parent)
        self.subtitle_cache = SubtitleCache(self.images.directory.parent / "subtitles")
        self.tmdb = TmdbClient(self.images.directory.parent / "tmdb")
        # Local files and Jellyfin are served as a built-in addon on 127.0.0.1.
        self.local_config = local_source.Config()
        self.local: local_source.LocalSource | None = None
        self.jellyfin_items: dict[str, str] = {}  # video id -> Jellyfin item id
        try:
            secret, device = local_source.identity(self.database.path.with_name("local-addon.json"))
            self.local = local_source.LocalSource(lambda: self.local_config, secret, VERSION,
                                                  device)
        except OSError:
            log.warning("Local media addon unavailable", exc_info=True)
        self.addon_client.disk_dir = self.images.directory.parent / "meta"
        self.addon_health: dict[int, str] = {}
        self.browse_worker = ThreadPoolExecutor(max_workers=6, thread_name_prefix="browse")
        self.home: HomeView | None = None
        self.home_dirty = True
        self.search: SearchView | None = None
        self.discover: DiscoverView | None = None
        self.stream_chip = "All"
        self.addon_rows: list[list[Gtk.Button]] = []
        self.window_height = 0
        self.tint_timer = 0
        self.tint_key = ""
        self.library: LibraryView | None = None
        self.details: DetailsView | None = None
        self.streams: StreamsView | None = None
        self.playback: PlaybackView | None = None
        self.pending_playback: object | None = None
        self.addon_worker = ThreadPoolExecutor(max_workers=1)
        self.addon_job: Future | None = None
        self.closed = False
        self.profiles: list[Profile] = []
        self.active_profile: ProfileData | None = None
        self.policy = BackPolicy()
        self.player_stop: Callable[[], None] | None = None
        self.dialog: Gtk.Window | None = None
        self.popover: Gtk.Popover | None = None
        self.exit_toast: Adw.Toast | None = None
        self.pages: dict[str, Adw.NavigationPage] = {}
        self.cards: dict[str, list[Gtk.Button]] = {}
        self.last_focus: dict[str, Gtk.Widget] = {}
        self.appearance = Appearance()
        self.nav = Adw.NavigationView()
        self.nav.set_hexpand(True)
        self.nav.set_animate_transitions(False)
        self.nav.set_pop_on_escape(False)
        self.toast = Adw.ToastOverlay()
        # Size everything for the screen before any widget is built (1080p = 1.0).
        layout.set_scale(self.monitor_scale())
        size = layout.current
        # The rail floats over the content so expanding it never moves the rows.
        root = Gtk.Overlay(child=self.nav)
        self.nav.set_margin_start(size.px(size.content_start) - size.px(size.focus_pad))
        self.rail = SideRail(self.open_section)
        self.rail.set_visible(False)
        root.add_overlay(self.rail)
        # Full-bleed artwork behind the whole UI: anchored top-right, faded into the background
        # on the left and bottom, with the rail and rows on top. Two pictures crossfade.
        stage = Gtk.Overlay(child=Gtk.Box(hexpand=True, vexpand=True))
        self.stage_box = Gtk.Box()
        self.stage_frame = Gtk.Overlay(child=self.stage_box, halign=Gtk.Align.END,
                                       valign=Gtk.Align.START, can_target=False, visible=False)
        self.stage_frame.set_overflow(Gtk.Overflow.HIDDEN)
        self.stage_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                     transition_duration=220)
        self.stage_pictures = [picture(-1, -1), picture(-1, -1)]
        for index, art in enumerate(self.stage_pictures):
            self.stage_stack.add_named(art, str(index))
        self.stage_frame.add_overlay(self.stage_stack)
        fade = Gtk.Box(hexpand=True, vexpand=True)
        fade.add_css_class("stage-fade")
        self.stage_frame.add_overlay(fade)
        self.stage_url = ""
        stage.add_overlay(self.stage_frame)
        stage.add_overlay(root)
        stage.set_measure_overlay(root, True)
        # Dialogs: a dimmed backdrop, and a full-window host the centred dialogs hang from.
        self.scrim = Gtk.Box(hexpand=True, vexpand=True, can_target=False, visible=False)
        self.scrim.add_css_class("scrim")
        stage.add_overlay(self.scrim)
        self.dialog_host = Gtk.Box(hexpand=True, vexpand=True, can_target=False)
        stage.add_overlay(self.dialog_host)
        # Ambient mode covers everything; any button dismisses it (see handle_action).
        self.ambient = AmbientScreen(self.images)
        stage.add_overlay(self.ambient)
        self.ambient_prefs = AmbientPrefs()
        self.last_input = time.monotonic()
        GLib.timeout_add_seconds(30, self.check_idle)
        self.addon_editor_pending = False
        self.addon_selected: int | None = None
        self.auto_pick: AutoPick | None = None
        self.profile_lock = parental.Lock()
        self.settings_unlocked = False
        self.phone: PhoneSetup | None = None
        self.metadata_prefs = MetadataPrefs()
        self.autoplay_chain = 0  # episodes started by the countdown in a row
        self.inhibit_cookie = 0
        self.afr = FrameRateMatcher()
        self.afr_switched = False
        self.update_release: updates.Release | None = None
        self.update_status = ""
        self.toast.set_child(stage)
        self.row_memory: dict[int, Gtk.Widget] = {}
        self.set_content(self.toast)
        for name in DESTINATIONS:
            if name != "Addons":
                self.make_page(name)
        self.build_page("Loading", [self.button("Retry", self.load_profiles)])
        self.nav.push_by_tag("Loading")
        self.nav.connect("notify::visible-page", self.on_page)
        self.remote = RemoteInput(self, self.handle_action, enable_cec=enable_cec)
        self.connect("close-request", self.on_close)
        self.connect("realize", self.watch_surface)
        self.connect("map", lambda *_: self.restore_focus())
        self.connect("notify::focus-widget", self.remember_focus)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        self.css = Gtk.CssProvider()
        self.tint_css = Gtk.CssProvider()
        self.subtitle_css = Gtk.CssProvider()
        self.apply_appearance(self.appearance)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.tint_css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        Gtk.StyleContext.add_provider_for_display(self.get_display(), self.subtitle_css,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 2)
        self.load_profiles()

    @staticmethod
    def monitor_scale() -> float:
        display = Gdk.Display.get_default()
        monitors = display.get_monitors() if display is not None else None
        if monitors is not None and monitors.get_n_items():
            geometry = monitors.get_item(0).get_geometry()
            return layout.scale_for(geometry.width, geometry.height)
        return 1.0

    def apply_appearance(self, appearance: Appearance) -> None:
        self.appearance = appearance
        self.css.load_from_data(themed_css(appearance, layout.current.scale).encode())
        self.set_tint(None)
        self.rail.buttons["Discover"].set_visible(appearance.show_discover)
        self.rail.set_active(self.section())
        layout.animations = not appearance.reduce_motion
        self.settings_hub.stack.set_transition_type(
            Gtk.StackTransitionType.NONE if appearance.reduce_motion
            else Gtk.StackTransitionType.CROSSFADE)
        self.stage_stack.set_transition_duration(0 if appearance.reduce_motion else 220)
        if self.active_profile is not None:
            self.render_settings()
        if not appearance.show_discover and self.section() == "Discover":
            self.open_section("Home")

    def set_tint(self, meta: Json | None) -> None:
        """Tint the background from the focused artwork after focus rests on it."""
        if self.tint_timer:
            GLib.source_remove(self.tint_timer)
            self.tint_timer = 0
        art = ""
        if meta is not None and self.appearance.dynamic_background:
            art = str(meta.get("background") or meta.get("poster") or "")
        if not art:
            self.tint_key = ""
            self.tint_css.load_from_data(b"")
            return
        if art == self.tint_key:
            return

        def compute() -> bool:
            self.tint_timer = 0
            self.tint_key = art
            appearance = self.appearance

            def apply(color: tuple[float, float, float] | None) -> None:
                if self.closed or self.tint_key != art or self.appearance is not appearance:
                    return
                if color is None:
                    self.tint_css.load_from_data(b"")
                    return
                tint = tinted_background(appearance.palette.background, color)
                # Redefining the color (not only the window) keeps the artwork's fade seamless.
                self.tint_css.load_from_data(
                    f"@define-color background {tint}; window {{ background-color: {tint}; }}"
                    .encode())

            self.images.average_color(art, apply)
            return GLib.SOURCE_REMOVE

        self.tint_timer = GLib.timeout_add(400, compute)

    def load_appearance(self, profile: ProfileData) -> None:
        default = Appearance()
        self.apply_appearance(default)
        self.submit_browse(profile, lambda: self.appearance is default,
                           lambda: Appearance.load(profile.get_setting("appearance")),
                           self.apply_appearance, self.notify)

    def watch_surface(self, _window: Gtk.Window) -> None:
        surface = self.get_surface()
        surface.connect("layout", self.update_safe_area)
        self.update_safe_area(surface, surface.get_width(), surface.get_height())

    def set_stage_art(self, url: str) -> None:
        """Crossfade the full-bleed backdrop. A late image for an old title is dropped."""
        if url == self.stage_url:
            return
        self.stage_url = url
        if not url:
            self.stage_frame.set_visible(False)
            return
        shown = self.stage_stack.get_visible_child_name()
        target = self.stage_pictures[0 if shown == "1" else 1]
        name = "0" if shown == "1" else "1"

        def ready() -> None:
            self.stage_stack.set_visible_child_name(name)
            self.stage_frame.set_visible(self.section() == "Home")

        self.images.show(target, url, 1920, 1080, current=lambda: self.stage_url == url,
                         ready=ready)

    def update_safe_area(self, _surface: Gdk.Surface, width: int, height: int) -> None:
        size = layout.current
        self.stage_box.set_size_request(round(width * size.stage_width),
                                        round(height * size.stage_height))
        if height != self.window_height:
            self.window_height = height
            if self.home is not None:
                self.home.set_window_height(height)

    @staticmethod
    def button(label: str, callback: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=label)
        button.connect("clicked", lambda _: callback())
        return button

    def run_db(self, job: Callable[[], Result], done: Callable[[Result], None]) -> None:
        if self.busy:
            return
        self.busy = True

        def finish(future: Future[Result]) -> bool:
            if self.closed:
                return GLib.SOURCE_REMOVE
            self.busy = False
            try:
                result = future.result()
            except Exception as error:
                log.exception("Database operation failed")
                self.toast.add_toast(Adw.Toast.new(str(error)))
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        self.worker.submit(job).add_done_callback(lambda future: GLib.idle_add(finish, future))

    def load_profiles(self) -> None:
        self.run_db(self.database.initialize, self.choose_initial_profile)

    def startup_file(self) -> Path:
        return self.database.path.with_name("startup.json")

    def choose_initial_profile(self, profiles: list[Profile]) -> None:
        self.profiles = profiles
        try:
            startup = json.loads(self.startup_file().read_text())
        except (OSError, ValueError):
            startup = {}
        last = next((profile for profile in profiles
                     if isinstance(startup, dict) and startup.get("mode") == "Last"
                     and profile.id == startup.get("last")), None)
        if len(profiles) == 1 or last is not None:
            self.switch_profile(last or profiles[0])
        else:
            self.active_profile = None
            self.trakt.start(None)
            if self.search is not None:
                self.search.cancel()
            self.apply_appearance(Appearance())
            buttons = [avatar(profile) for profile in profiles]
            for button, profile in zip(buttons, profiles):
                button.connect("clicked", lambda _, profile=profile: self.switch_profile(profile))
            self.build_page("Choose a profile", buttons, grid=True)
            self.nav.replace([self.pages["Choose a profile"]])

    def switch_profile(self, profile: Profile) -> None:
        """Ask for the profile's PIN first when it has one."""
        # One small settings row: read directly so switching stays immediate.
        lock = parental.Lock.load(
            self.database.for_profile(profile.id).get_setting(parental.SETTING))
        if not lock.pin:
            self.activate_profile(profile, lock)
            return
        anchor = self.page_focus() or self.rail_button("Home")
        self.ask_pin(anchor, f"{profile.name}'s PIN", lock.pin,
                     lambda: self.activate_profile(profile, lock))

    def ask_pin(self, anchor: Gtk.Widget, heading: str, stored: str,
                unlocked: Callable[[], None]) -> None:
        """PIN keypad dialog; the check runs off the main loop (scrypt is deliberately slow)."""
        def entered(pin: str) -> None:
            def verdict(future: Future) -> bool:
                if future.exception() is None and future.result():
                    self.close_popover()
                    unlocked()
                else:
                    self.close_popover()
                    self.notify("Wrong PIN.")
                return GLib.SOURCE_REMOVE

            self.browse_worker.submit(parental.check_pin, pin, stored).add_done_callback(
                lambda future: GLib.idle_add(verdict, future))

        body, focus = pin_pad(entered)
        self.show_popover(anchor, body, focus, title=heading)

    def activate_profile(self, profile: Profile, lock: parental.Lock | None = None) -> None:
        data = self.database.for_profile(profile.id)
        self.local_config = local_source.Config.load(data.get_setting(local_source.SETTING))
        if self.local_config.active:
            self.worker.submit(self.sync_local_addon, data)
        self.profile_lock = lock or parental.Lock()
        parental.set_current(self.profile_lock)
        self.settings_unlocked = False
        self.worker.submit(self.remember_last_profile, profile.id)
        if self.search is not None:
            self.search.cancel()
        self.active_profile = self.database.for_profile(profile.id)
        self.load_appearance(self.active_profile)
        self.stream_chip = "All"
        active = self.active_profile

        def chip_loaded(values: tuple[object, object, object, object]) -> None:
            name, timeout, ambient, metadata = values
            self.ambient_prefs = AmbientPrefs.load(ambient)
            self.metadata_prefs = MetadataPrefs.load(metadata)
            self.stream_chip = name if isinstance(name, str) and name else "All"
            self.addon_client.timeout = timeout if timeout in TIMEOUTS else TIMEOUT

        self.submit_browse(active, lambda: True,
                           lambda: (active.get_setting("stream_chip", "All"),
                                    active.get_setting(TIMEOUT_SETTING, TIMEOUT),
                                    active.get_setting(AMBIENT_SETTING),
                                    active.get_setting(METADATA_SETTING)),
                           chip_loaded, lambda _: None)
        self.submit_browse(active, lambda: True,
                           lambda: updates.due(active.get_setting(updates.SETTING), time.time()),
                           lambda due: self.check_updates() if due else None, lambda _: None)
        self.home_dirty = True
        self.last_focus.clear()
        self.prepare_home()
        self.prepare_collection_pages(self.active_profile)
        self.trakt.start(self.active_profile)
        self.nav.replace([self.pages["Home"]])
        self.restore_focus()

    def build_page(self, name: str, buttons: list[Gtk.Button], *, grid: bool = False,
                   note: str = "", vertical: bool = False,
                   aside: Gtk.Widget | None = None, header: Gtk.Widget | None = None) -> None:
        panel = name in PANEL_PAGES
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        title = Gtk.Label(label=name, xalign=0)
        title.add_css_class("section-title")
        body.append(title)
        if panel:
            body.add_css_class("panel-shell")
        if note:
            body.append(Gtk.Label(label=note, xalign=0, wrap=True, selectable=False,
                                  css_classes=["panel-note"] if panel else []))
        if header is not None:
            body.append(header)
        if grid:
            body.append(profile_grid(buttons))
        else:
            settings = vertical
            row = Gtk.Box(spacing=12, orientation=Gtk.Orientation.VERTICAL if settings
                          else Gtk.Orientation.HORIZONTAL)
            listing = ScrollBody(row) if settings else row
            if aside is not None:
                # Two columns: categories on the left, the focused category's panel on the right.
                columns = Gtk.Box(spacing=36, vexpand=True)
                listing.set_hexpand(False)
                listing.set_size_request(380, -1)
                columns.append(listing)
                aside.set_hexpand(True)
                columns.append(aside)
                body.append(columns)
            else:
                body.append(listing)
            for button in buttons:
                if settings and panel:
                    button.add_css_class("list-row")
                    child = button.get_child()
                    if isinstance(child, Gtk.Label):
                        child.set_xalign(0)
                row.append(button)
        self.cards[name] = buttons
        self.last_focus.pop(name, None)
        if name in self.pages:
            self.pages[name].set_child(body)
            if self.section() == name:
                self.restore_focus()
        else:
            page = Adw.NavigationPage.new(body, name)
            page.set_tag(name)
            if panel:
                page.add_css_class("panel-page")
            self.pages[name] = page
            self.nav.add(page)

    def make_page(self, name: str) -> None:
        if name == "Settings":
            self.settings_hub = SettingsHub(self.enter_settings_category)
            self.settings_values: dict[str, object] = {}
            self.cards["Settings"] = self.settings_hub.categories
            page = Adw.NavigationPage.new(self.settings_hub, "Settings")
            page.set_tag("Settings")
            page.add_css_class("panel-page")
            self.pages["Settings"] = page
            self.nav.add(page)
            self.render_settings()
            return
        if name == "Discover":
            self.build_page(name, [self.button("Home", lambda: self.open_section("Home"))])
        else:
            self.build_page(name, [])

    def notify(self, message: str) -> None:
        self.toast.add_toast(Adw.Toast.new(message))

    def submit_browse(self, profile: ProfileData, current: Callable[[], bool],
                      job: Callable[[], Result], done: Callable[[Result], None],
                      failed: Callable[[str], None]) -> None:
        def finish(future: Future[Result]) -> bool:
            if self.closed or self.active_profile is not profile or not current():
                return GLib.SOURCE_REMOVE
            try:
                result = future.result()
            except AddonError as error:
                failed(str(error))
            except Exception:
                log.exception("Browsing operation failed")
                failed("Could not load or save this item.")
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        future = self.browse_worker.submit(job)
        future.add_done_callback(lambda result: GLib.idle_add(finish, result))

    def prepare_home(self) -> None:
        profile = self.active_profile
        if profile is None or not self.home_dirty:
            return
        self.home_dirty = False
        self.last_focus.pop("Home", None)

        def submit(job: Callable, done: Callable, failed: Callable) -> None:
            self.submit_browse(profile, lambda: self.home is view, job, done, failed)

        view = HomeView(profile, self.addon_client, self.images, submit, self.open_details,
                        lambda: self.content_ready("Home"),
                        trakt_configured=self.trakt.client.configured,
                        show_art=self.set_stage_art, see_all=self.see_all)
        self.home = view
        view.set_window_height(self.window_height)
        self.pages["Home"].set_child(view)
        self.pages["Home"].add_css_class("home-page")

    def see_all(self, addon: Addon, catalog: Json) -> None:
        """Open the whole catalog of a Home row in Discover."""
        if self.discover is None:
            return
        self.discover.show_catalog(addon.url, catalog["type"], catalog["id"])
        self.open_section("Discover")

    def prepare_collection_pages(self, profile: ProfileData) -> None:
        def submit_search(job: Callable, done: Callable, failed: Callable) -> None:
            self.submit_browse(profile, lambda: self.search is search, job, done, failed)

        def submit_library(job: Callable, done: Callable, failed: Callable) -> None:
            self.submit_browse(profile, lambda: self.library is library, job, done, failed)

        def submit_discover(job: Callable, done: Callable, failed: Callable) -> None:
            self.submit_browse(profile, lambda: self.discover is discover, job, done, failed)

        search = SearchView(profile, self.addon_client, self.images, submit_search,
                            self.open_details, lambda: self.content_ready("Search"))
        library = LibraryView(profile, self.images, submit_library, self.open_details,
                              lambda: self.content_ready("Library"))
        discover = DiscoverView(profile, self.addon_client, self.images, submit_discover,
                                self.open_details, lambda: self.content_ready("Discover"))
        self.search, self.library, self.discover = search, library, discover
        self.pages["Search"].set_child(search)
        self.pages["Library"].set_child(library)
        self.pages["Discover"].set_child(discover)

    def page_focus(self) -> Gtk.Widget | None:
        focus = self.get_focus()
        if self.section() == "Search" and self.search is not None and focus is not None:
            if focus.is_ancestor(self.search.entry):
                return self.search.entry
        return focus

    def focus_rows(self, section: str) -> list[list[Gtk.Widget]]:
        if section == "Home" and self.home is not None:
            return self.home.focus_rows()
        if section == "Search" and self.search is not None:
            return self.search.focus_rows()
        if section == "Library" and self.library is not None:
            return self.library.focus_rows()
        if section == "Discover" and self.discover is not None:
            return self.discover.focus_rows()
        if section == "Addons":
            return self.addon_rows
        if section == "Settings":
            return [self.settings_hub.categories, *self.settings_hub.rows.values()]
        if section == "Details" and self.details is not None:
            return self.details.focus_rows()
        if section == "Streams" and self.streams is not None:
            return self.streams.focus_rows()
        cards = self.cards.get(section, [])
        return [cards] if cards else []

    def content_ready(self, section: str) -> None:
        if self.section() != section:
            return
        focus = self.page_focus()
        if focus in self.rail.buttons.values() and (section != "Home" or section in self.last_focus):
            return
        if not any(focus in row for row in self.focus_rows(section)):
            self.restore_focus()

    def open_details(self, card: PosterCard) -> None:
        profile = self.active_profile
        if profile is None:
            return
        origin = self.section()
        self.last_focus[origin] = card
        type_, item_id = card.meta["type"], card.meta["id"]

        def toggle() -> None:
            view.library_button.set_sensitive(False)

            def done(saved: bool) -> None:
                view.set_saved(saved)
                view.library_button.set_sensitive(True)
                self.content_ready("Details")

            def failed(error: str) -> None:
                view.library_button.set_sensitive(True)
                self.notify(error)
                self.content_ready("Details")

            self.set_library(view.meta, not view.saved, done, failed)

        def mark_watched() -> None:
            progress = Progress(type_, item_id, "", 0, 0, True,
                                datetime.now(timezone.utc).isoformat())
            view.mark_button.set_sensitive(False)

            def change() -> None:
                profile.put_progress(progress)

            def done(_: None) -> None:
                view.mark_button.set_sensitive(True)
                view.record_progress(progress)
                self.trakt.mark(profile, progress)
                self.refresh_continue_watching()
                self.notify("Marked watched")
                self.content_ready("Details")

            def failed(error: str) -> None:
                view.mark_button.set_sensitive(True)
                self.notify(error)

            self.submit_browse(profile, current, change, done, failed)

        def series_marks(button: Gtk.Button) -> None:
            season = view.current_season

            def apply(season_number: int | None, watched: bool) -> None:
                self.close_popover()
                marks = bulk_marks(view.meta, season_number, watched)
                if not marks:
                    return

                def change() -> list[Progress]:
                    for mark in marks:
                        profile.put_progress(mark)
                    return [item for item in list_progress(profile)
                            if (item.type, item.meta_id) == (type_, item_id)]

                def done(progress: list[Progress]) -> None:
                    if self.details is view:
                        view.update_progress(progress)
                    for mark in marks:
                        self.trakt.mark(profile, mark, watched=watched)
                    self.refresh_continue_watching()
                    scope = f"Season {season_number}" if season_number is not None else "Series"
                    self.notify(f"{scope} marked {'watched' if watched else 'unwatched'}")

                self.submit_browse(profile, current, change, done, self.notify)

            items = []
            if season is not None:
                label_ = f"Season {season}" if season else "Specials"
                items += [dialog_button(f"Mark {label_} watched", lambda: apply(season, True),
                                        menu=True),
                          dialog_button(f"Mark {label_} unwatched", lambda: apply(season, False),
                                        menu=True)]
            items += [dialog_button("Mark whole series watched", lambda: apply(None, True),
                                    menu=True),
                      dialog_button("Mark whole series unwatched", lambda: apply(None, False),
                                    menu=True)]
            self.show_popover(button, menu_list(items), items[0], title=title(view.meta))

        view = DetailsView(card.meta, self.images, self.request_playback, toggle,
                           lambda: self.content_ready("Details"),
                           mark_watched if type_ == "movie" else None,
                           series_marks if type_ == "series" else None)
        self.details = view
        page = Adw.NavigationPage.new(view, "Details")
        page.set_tag("Details")
        self.nav.push(page)

        def current() -> bool:
            return self.details is view

        def load(*, refresh: bool = False) -> None:
            view.loading()

            def retry() -> None:
                load(refresh=True)

            def local() -> tuple[list[Addon], list[Progress], bool]:
                progress = [item for item in list_progress(profile)
                            if (item.type, item.meta_id) == (type_, item_id)]
                saved = any((item.type, item.meta_id) == (type_, item_id)
                            for item in profile.list_library())
                return profile.list_addons(), progress, saved

            def local_ready(result: tuple[list[Addon], list[Progress], bool]) -> None:
                addons, progress, saved = result

                def unavailable(error: str) -> None:
                    view.loaded({}, progress, saved)
                    view.offer_retry(error, retry)

                def metadata_ready(meta: Json) -> None:
                    if meta and not parental.visible({**view.meta, **meta}):
                        view.loaded(meta, progress, saved)
                        view.play_button.set_sensitive(False)
                        view.message("This title is above this profile's age limit.")
                    elif meta:
                        view.loaded(meta, progress, saved)
                        self.enrich_details(view)
                        if type_ == "series" and not view.seasons:
                            view.offer_retry("No episodes available.", retry)
                    else:
                        unavailable("No addon returned details for this title.")

                self.submit_browse(profile, current,
                                   lambda: find_meta(self.addon_client, addons, type_, item_id,
                                                     refresh=refresh),
                                   metadata_ready, unavailable)

            self.submit_browse(profile, current, local, local_ready,
                               lambda error: view.offer_retry(error, retry))

        load()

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

        def options() -> tuple[float, bool, str, str, float, bool, dict[str, str], str,
                               PlaybackPrefs, SeriesPrefs, SkipPrefs, str | None,
                               SubtitlePrefs, str, AVPrefs]:
            items = [item for item in list_progress(profile)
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
                                                         self.report_jellyfin(event, item)),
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
        """Switch the TV to a refresh rate that fits the video (KDE / X11 tools)."""
        view = self.playback

        def done(future: Future) -> bool:
            label = future.result() if future.exception() is None else None
            self.afr_switched = self.afr_switched or bool(label)
            if self.playback is view and view is not None:
                view.show_osd(f"Display: {label}" if label else
                              "This display has no matching refresh rate; keeping the current one")
            return GLib.SOURCE_REMOVE

        if fps:
            self.browse_worker.submit(self.afr.match, fps).add_done_callback(
                lambda future: GLib.idle_add(done, future))

    def stop_playback(self) -> None:
        if self.afr_switched:
            self.afr_switched = False
            self.browse_worker.submit(self.afr.restore)  # back to the desktop's own mode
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

    def refresh_trakt(self) -> None:
        profile, home, details = self.active_profile, self.home, self.details
        if profile is None or home is None:
            return
        self.refresh_continue_watching()

        def loaded(result: tuple[list[Addon], list[Json], list[Progress]]) -> None:
            addons, watchlist, progress = result
            home.update_watchlist(addons, watchlist)
            if details is not None and self.details is details and self.playback is None:
                details.update_progress([item for item in progress
                                         if (item.type, item.meta_id) ==
                                         (details.meta["type"], details.meta["id"])])

        def snapshot() -> tuple[list[Addon], list[Json], list[Progress]]:
            remote, watchlist = cached_snapshot(profile)
            return profile.list_addons(), watchlist, merge_progress(profile.list_progress(), remote)

        self.submit_browse(profile, lambda: self.home is home, snapshot, loaded, self.notify)

    def refresh_continue_watching(self) -> None:
        profile, home = self.active_profile, self.home
        if profile is None or home is None:
            return

        def refresh(future: Future[tuple[list[Addon], list[Progress]]]) -> bool:
            if self.closed or self.active_profile is not profile or self.home is not home:
                return GLib.SOURCE_REMOVE
            try:
                addons, progress = future.result()
            except Exception:
                log.exception("Could not refresh Continue Watching")
                return GLib.SOURCE_REMOVE
            previous = self.last_focus.get("Home")
            previous_key = ((previous.meta["type"], previous.meta["id"])
                            if isinstance(previous, PosterCard)
                            and previous in home.continue_row.buttons else None)
            home.update_continue(addons, progress)
            if previous_key is not None:
                replacement = next((card for card in home.continue_row.buttons
                                    if isinstance(card, PosterCard)
                                    and (card.meta["type"], card.meta["id"]) == previous_key), None)
                if replacement is not None:
                    self.last_focus["Home"] = replacement
                    if self.section() == "Home":
                        self.restore_focus()
            return GLib.SOURCE_REMOVE

        job = self.worker.submit(lambda: (profile.list_addons(), list_progress(profile)))
        job.add_done_callback(lambda future: GLib.idle_add(refresh, future))

    def set_library(self, meta: Json, saved: bool, done: Callable[[bool], None],
                    failed: Callable[[str], None]) -> None:
        profile = self.active_profile
        if profile is None:
            return
        type_, item_id = meta["type"], meta["id"]

        def change() -> bool:
            if saved:
                profile.put_library(type_, item_id, json.dumps(meta))
            else:
                profile.delete_library(type_, item_id)
            return saved

        def changed(added: bool) -> None:
            if self.library is not None:
                self.library.dirty = True
                if self.section() == "Library":
                    self.library.load()
            done(added)

        self.submit_browse(profile, lambda: True, change, changed, failed)

    def edit_accent(self, anchor: Gtk.Widget) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        entry = Gtk.Entry(text=self.appearance.accent, placeholder_text="RRGGBB", max_length=7)
        message = Gtk.Label(label="Six-digit hex color, for example 38D9DC", xalign=0)
        message.add_css_class("dialog-message")
        body.append(message)
        body.append(entry)
        keys, first = entry_keys(entry, "", alphabet="ABCDEF", space=False)
        body.append(keys)

        def save() -> None:
            value = accent_hex(entry.get_text())
            if not value:
                message.set_label("Enter six hexadecimal digits.")
                return
            self.close_popover()
            self.save_appearance(replace(self.appearance, accent=value))

        entry.connect("activate", lambda _: save())
        body.append(action_row([dialog_button("Use theme accent", self.reset_accent),
                                dialog_button("Save", save)]))
        self.show_popover(anchor, body, first, title="Custom accent")

    def reset_accent(self) -> None:
        self.close_popover()
        self.save_appearance(replace(self.appearance, accent=""))

    def save_appearance(self, appearance: Appearance) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def saved(_: None) -> None:
            self.apply_appearance(appearance)

        self.run_db(lambda: profile.set_setting("appearance", asdict(appearance)), saved)

    def open_home_rows(self) -> None:
        self.render_home_rows(None)
        self.nav.push_by_tag("Home rows")
        self.load_home_rows()

    def load_home_rows(self, selected: str = "") -> None:
        profile = self.active_profile
        if profile is None:
            return
        configured = self.trakt.client.configured

        def read() -> tuple[list[tuple[str, str]], RowLayout]:
            names = [(CONTINUE, "Continue Watching"), (RECENT, "Recently Watched")]
            if configured:
                names.append((WATCHLIST, "Trakt Watchlist"))
            names.extend((key, name) for key, name, _, _ in catalog_rows(profile.list_addons()))
            return names, RowLayout.load(profile.get_setting(SETTING))

        self.submit_browse(profile, lambda: self.section() == "Home rows", read,
                           lambda result: self.render_home_rows(result, selected), self.notify)

    def render_home_rows(self, result: tuple[list[tuple[str, str]], RowLayout] | None,
                         selected: str = "") -> None:
        if result is None:
            self.build_page("Home rows", [self.button("Back", self.handle_back)],
                            note="Loading rows…", vertical=True)
            return
        names, layout = result
        labels = dict(names)
        order = layout.arrange(labels)
        buttons = []
        focus = None
        for key in order:
            state = "Shown" if layout.visible(key) else "Hidden"
            button = self.button(f"{labels[key]} · {state}", lambda: None)
            button.connect("clicked", self.home_row_actions, key, order, layout)
            buttons.append(button)
            if key == selected:
                focus = button
        self.build_page("Home rows", buttons, vertical=True,
                        note="Choose a row to show, hide or move it.")
        if focus is not None:
            self.last_focus["Home rows"] = focus
            focus.grab_focus()

    def home_row_actions(self, anchor: Gtk.Button, key: str, order: list[str],
                         layout: RowLayout) -> None:
        items: list[Gtk.Button] = []

        def save(updated: RowLayout) -> None:
            profile = self.active_profile
            self.close_popover()
            if profile is None:
                return

            def saved(_: None) -> None:
                self.home_dirty = True
                if self.section() == "Home rows":
                    self.load_home_rows(key)

            self.run_db(lambda: profile.set_setting(SETTING, updated.dump()), saved)

        toggle = dialog_button("Hide row" if layout.visible(key) else "Show row",
                               lambda: save(layout.toggled(key)), menu=True)
        items.append(toggle)
        index = order.index(key)
        for label_text, offset in (("Move up", -1), ("Move down", 1)):
            if 0 <= index + offset < len(order):
                items.append(dialog_button(label_text, lambda offset=offset: save(
                    layout.moved(order, key, offset)), menu=True))
        name = anchor.get_label() or ""
        self.show_popover(anchor, menu_list(items), toggle, title=name.split(" · ")[0])

    def open_subtitles(self) -> None:
        self.render_subtitles(None)
        self.nav.push_by_tag("Subtitles")
        self.load_subtitles()

    def load_subtitles(self, selected: int = 0) -> None:
        profile = self.active_profile
        if profile is None:
            return
        self.submit_browse(
            profile, lambda: self.section() == "Subtitles",
            lambda: (SubtitleStyle.load(profile.get_setting(SUBTITLE_SETTING)),
                     subtitle_scale(profile)),
            lambda result: self.render_subtitles(result, selected), self.notify)

    def render_subtitles(self, result: tuple[SubtitleStyle, float] | None,
                         selected: int = 0) -> None:
        if result is None:
            self.build_page("Subtitles", [self.button("Back", self.handle_back)],
                            note="Loading…", vertical=True)
            return
        style, scale = result
        sizes = list(SUBTITLE_SIZES)
        next_size = sizes[(sizes.index(scale) + 1) % len(sizes)]

        def change(updated: SubtitleStyle, index: int) -> None:
            self.save_subtitles(updated, None, index)

        def on_off(value: bool) -> str:
            return "On" if value else "Off"

        buttons = [
            self.button(f"Size · {SUBTITLE_SIZES[scale]}",
                        lambda: self.save_subtitles(style, next_size, 0)),
            self.button(f"Position · {style.position}% from bottom",
                        lambda: change(style.cycled("position"), 1)),
            self.button(f"Bold · {on_off(style.bold)}", lambda: change(style.cycled("bold"), 2)),
            self.button(f"Text color · {color_name(style.color)}",
                        lambda: change(style.cycled("color"), 3)),
            self.button(f"Background color · {color_name(style.back_color)}",
                        lambda: change(style.cycled("back_color"), 4)),
            self.button(f"Background opacity · {style.back_opacity}%",
                        lambda: change(style.cycled("back_opacity"), 5)),
            self.button(f"Outline color · {color_name(style.outline_color)}",
                        lambda: change(style.cycled("outline_color"), 6)),
            self.button(f"Styled subtitles (ASS) · {on_off(style.styled_ass)}",
                        lambda: change(style.cycled("styled_ass"), 7)),
        ]
        stage = Gtk.Box(halign=Gtk.Align.CENTER, height_request=150, valign=Gtk.Align.END)
        stage.add_css_class("subtitle-stage")
        preview = Gtk.Label(label="This is how subtitles will look.", valign=Gtk.Align.END)
        preview.add_css_class("subtitle-preview")
        stage.append(preview)
        self.subtitle_css.load_from_data(style.preview_css(scale).encode())
        self.build_page("Subtitles", buttons, vertical=True, header=stage,
                        note="OK steps through each option. Changes apply to the next video.")
        target = buttons[min(selected, len(buttons) - 1)]
        self.last_focus["Subtitles"] = target
        if self.section() == "Subtitles":
            target.grab_focus()

    def save_subtitles(self, style: SubtitleStyle, scale: float | None, index: int) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def store() -> None:
            profile.set_setting(SUBTITLE_SETTING, style.dump())
            if scale is not None:
                profile.set_setting("sub_scale", scale)

        self.run_db(store, lambda _: self.load_subtitles(index))

    def load_settings_values(self) -> None:
        """Read everything the Settings panes show, off the main loop, then redraw them."""
        profile = self.active_profile
        if profile is None:
            return

        def read() -> dict[str, object]:
            auth = profile.get_trakt_auth()
            addons = profile.list_addons()
            return {
                "alang": str(profile.get_setting("alang", "") or ""),
                "slang": str(profile.get_setting("slang", "") or ""),
                "sub_scale": subtitle_scale(profile),
                "next_episode": bool(profile.get_setting("next_episode", True)),
                "hwdec": profile.get_setting("hwdec", "auto") != "off",
                "hwdec_mode": hwdec_mode(profile.get_setting(HWDEC_SETTING, "auto")),
                "av": AVPrefs.load(profile.get_setting(AV_SETTING)),
                "addons": len(addons),
                "addon_list": [(addon.id, addon_name(addon), addon.url, addon.enabled)
                               for addon in addons],
                "profile": next((item.name for item in self.profiles
                                 if item.id == profile.profile_id), ""),
                "trakt": auth.username if auth is not None else "",
                "sync_queue": len(sync_queue.load(profile.get_setting(sync_queue.QUEUE_SETTING))),
                "sync_state": sync_state(profile.get_setting(sync_queue.STATUS_SETTING)),
                "commit": build_commit(),
                "smart": StreamPrefs.load(profile.get_setting(SMART_SETTING)),
                "player": PlaybackPrefs.load(profile.get_setting(PLAYBACK_SETTING)),
                "skip": SkipPrefs.load(profile.get_setting(SKIP_SETTING)),
                "subtitles": SubtitlePrefs.load(profile.get_setting(SUBS_SETTING)),
                "addon_timeout": profile.get_setting(TIMEOUT_SETTING, TIMEOUT),
                "diagnostics": self.system_facts(len(addons)),
                "ambient": AmbientPrefs.load(profile.get_setting(AMBIENT_SETTING)),
                "metadata": MetadataPrefs.load(profile.get_setting(METADATA_SETTING)),
                "startup": self.startup_mode(),
                "update_auto": (profile.get_setting(updates.SETTING) or {}).get("auto", True)
                if isinstance(profile.get_setting(updates.SETTING), dict) else True,
                "audio_devices": self.audio_devices(),
            }

        def loaded(values: dict[str, object]) -> None:
            self.settings_values = values
            ambient = values.get("ambient")
            if isinstance(ambient, AmbientPrefs):
                self.ambient_prefs = ambient
            timeout = values.get("addon_timeout")
            self.addon_client.timeout = timeout if timeout in TIMEOUTS else TIMEOUT
            self.render_settings()

        self.submit_browse(profile, lambda: True, read, loaded, self.notify)

    def render_settings(self) -> None:
        values = self.settings_values
        hub = self.settings_hub
        appearance = self.appearance

        def toggle_appearance(field: str) -> Callable[[Gtk.Button], None]:
            return lambda _: self.save_appearance(
                replace(appearance, **{field: not getattr(appearance, field)}))

        def next_theme(_: Gtk.Button) -> None:
            names = list(THEMES)
            self.save_appearance(replace(
                appearance, theme=names[(names.index(appearance.theme) + 1) % len(names)]))

        def save(key: str, value: object) -> Callable[[Gtk.Button], None]:
            return lambda _: self.save_setting(key, value)

        def language(key: str) -> Callable[[Gtk.Button], None]:
            def edit(button: Gtk.Button) -> None:
                current = str(values.get(key, ""))
                body, focus = name_editor(current, lambda text: (
                    self.close_popover(), self.save_setting(key, text.strip()))[-1],
                    placeholder="Language codes (eng, spa)", comma=True)
                self.show_popover(button, body, focus, title=(
                    "Audio languages" if key == "alang" else "Subtitle languages"),
                    message="Three-letter codes in order of preference, e.g. eng,spa")
            return edit

        scale = values.get("sub_scale", 1.0)
        sizes = list(SUBTITLE_SIZES)
        next_size = sizes[(sizes.index(scale) + 1) % len(sizes)] if scale in sizes else 1.0
        trakt = ("Not available in this build" if not self.trakt.client.configured
                 else f"Connected as {values['trakt']}" if values.get("trakt")
                 else "Not connected")
        count = len(self.profiles)
        addons = values.get("addons")
        installed = values.get("addon_list") or []
        active = values.get("profile") or ""

        def open_addon(addon_id: int) -> Callable[[Gtk.Button], None]:
            return lambda _: self.open_addons(selected=addon_id)

        panes: dict[str, list[SettingGroup]] = {
            "Profiles": [SettingGroup("This profile", self.protection_rows(values)),
                         SettingGroup("Profiles", [
                SettingRow("Who's watching", "Switch to another profile", str(active),
                           icon="avatar-default-symbolic",
                           action=lambda _: self.open_profiles(), chevron=True),
                SettingRow("Manage profiles", "Add, rename or delete profiles",
                           f"{count} profile{'s' if count != 1 else ''}" if count else "",
                           icon="system-users-symbolic",
                           action=lambda _: self.open_profiles(), chevron=True),
            ])],
            "Content & Discovery": [
                SettingGroup("Addons", [
                    SettingRow("Install addon", "Add a Stremio addon by its manifest URL",
                               icon="list-add-symbolic",
                               action=lambda _: self.open_addons(install=True)),
                    SettingRow("Set up from phone", "Type addon links and languages on your "
                               "phone instead of the remote", icon="phone-symbolic",
                               action=self.start_phone_setup, chevron=True),
                    SettingRow("Addon timeout", "How long to wait for each addon request",
                               f"{values.get('addon_timeout', TIMEOUT)} s",
                               action=lambda _: self.save_setting(TIMEOUT_SETTING, TIMEOUTS[
                                   (TIMEOUTS.index(values.get("addon_timeout", TIMEOUT))
                                    + 1) % len(TIMEOUTS)]
                                   if values.get("addon_timeout", TIMEOUT) in TIMEOUTS
                                   else TIMEOUT)),
                    SettingRow("Manage addons", "Edit, reorder, disable or remove addons",
                               f"{addons} installed" if isinstance(addons, int) else "",
                               icon="application-x-addon-symbolic",
                               action=lambda _: self.open_addons(), chevron=True),
                ]),
                SettingGroup("Installed addons", [
                    SettingRow(str(name), str(url), "On" if enabled else "Off",
                               action=open_addon(int(addon_id)), chevron=True)
                    for addon_id, name, url, enabled in installed
                ]),
                SettingGroup("Home screen", [
                    SettingRow("Home rows", "Reorder rows and choose which ones are shown",
                               icon="view-list-symbolic",
                               action=lambda _: self.open_home_rows(), chevron=True),
                    SettingRow("Show Discover in menu", "Browse full catalogs from the sidebar",
                               switch=appearance.show_discover,
                               action=toggle_appearance("show_discover")),
                ]),
            ],
            "Appearance": [
                SettingGroup("Theme", [
                    SettingRow("Theme", "Colors for every screen", appearance.theme,
                               action=next_theme),
                    SettingRow("Custom accent", "Your own highlight color",
                               appearance.accent or "Theme color", action=self.edit_accent),
                    SettingRow("Gradient focus outline",
                               "Green to purple outline; off uses the accent color",
                               switch=appearance.focus_gradient,
                               action=toggle_appearance("focus_gradient")),
                ]),
                SettingGroup("Display", [
                    SettingRow("OLED black", "Pure black background and darker panels",
                               switch=appearance.oled, action=toggle_appearance("oled")),
                    SettingRow("Reduce motion", "Turn off zoom, fades and smooth scrolling",
                               switch=appearance.reduce_motion,
                               action=toggle_appearance("reduce_motion")),
                ]),
            ],
            "Playback": [
                SettingGroup("Player", [
                    SettingRow("Next-episode autoplay", "Play the next episode after a countdown",
                               switch=bool(values.get("next_episode", True)),
                               action=save("next_episode", not values.get("next_episode", True))),
                    SettingRow("Hardware decoding",
                               "Auto tries the GPU and falls back to software by itself",
                               HWDEC[str(values.get("hwdec_mode", "auto"))][0],
                               action=save(HWDEC_SETTING, cycle(list(HWDEC), values.get(
                                   "hwdec_mode", "auto")))),
                ]),
                SettingGroup("Languages", [
                    SettingRow("Audio languages", "Preferred audio tracks, in order",
                               str(values.get("alang") or "Default"), action=language("alang")),
                    SettingRow("Subtitle languages", "Preferred subtitle tracks, in order",
                               str(values.get("slang") or "Default"), action=language("slang")),
                ]),
                SettingGroup("Subtitles", [
                    SettingRow("Subtitle size", "Applies to the next video",
                               SUBTITLE_SIZES.get(scale, "Default"),
                               action=save("sub_scale", next_size)),
                    SettingRow("Subtitle style", "Position, bold, colors, background and outline",
                               action=lambda _: self.open_subtitles(), chevron=True),
                    *self.subtitle_source_rows(values),
                ]),
            ],
            # Smart Playback (src/stream_selector.py) — appended to the Playback page.
            "Tracking": [SettingGroup("Trakt", [
                SettingRow("Trakt", "Sync watch history, progress and watchlist", trakt,
                           icon="view-refresh-symbolic",
                           action=lambda _: self.trakt.open(), chevron=True),
                *([SettingRow("Sync now", "Send waiting changes and fetch the latest",
                              str(values.get("sync_state") or ""),
                              action=lambda _: self.sync_now()),
                   SettingRow("Waiting to send", "Changes kept while Trakt couldn't be reached",
                              str(values.get("sync_queue", 0)))]
                  if values.get("trakt") else []),
            ])],
            "Advanced": [
                SettingGroup("Backup", [
                    SettingRow("Back up now", "Save every profile to the backup file",
                               icon="document-save-symbolic", action=self.backup),
                    SettingRow("Restore from backup", "Replace all profiles and data with the backup",
                               icon="document-revert-symbolic", action=self.confirm_restore),
                ]),
                SettingGroup("Storage", [
                    SettingRow("Clear image cache", "Delete downloaded posters and backdrops",
                               icon="user-trash-symbolic", action=self.clear_image_cache),
                    SettingRow("Clear metadata cache",
                               "Titles, episodes and artwork links saved from addons",
                               icon="user-trash-symbolic", action=lambda button: self.confirm(
                                   button, "Clear metadata cache?", "Clear",
                                   self.clear_metadata_cache,
                                   detail="Details load from your addons again.")),
                ]),
                SettingGroup("Diagnostics", [
                    *[SettingRow(name, value=value) for name, value in
                      values.get("diagnostics", [])],
                    SettingRow("Log file", str(log_path())),
                    SettingRow("Backup file", str(self.database.backup_path)),
                    SettingRow("Export diagnostics",
                               "Write a report without links, keys or tokens to your home "
                               "folder", icon="document-save-symbolic",
                               action=lambda _: self.export_diagnostics()),
                ]),
            ],
            "About": [
                SettingGroup("xCinemaLab", [
                    SettingRow("Version", value=VERSION),
                    SettingRow("Build", value=str(values.get("commit") or "…")),
                ]),
                SettingGroup("Updates", [
                    SettingRow("Check for updates", "Looks at GitHub Releases; nothing is "
                               "downloaded or installed", self.update_status or "Not checked",
                               icon="software-update-available-symbolic",
                               action=lambda _: self.check_updates(manual=True)),
                    *([SettingRow(f"What's new in {self.update_release.version}",
                                  "Release notes", action=self.show_release_notes,
                                  chevron=True)] if self.update_release else []),
                    SettingRow("How to update", "The command to run on the HTPC",
                               action=self.show_update_help, chevron=True),
                    SettingRow("Check automatically", "Once a day, with a notice when a new "
                               "version is out", switch=bool(values.get("update_auto", True)),
                               action=lambda _: self.save_setting(updates.SETTING, {
                                   "auto": not values.get("update_auto", True)})),
                ]),
                SettingGroup("Project", [
                    SettingRow("Source code", "github.com/CJNG20u/xlab-cinema"),
                    SettingRow("Open-source components", "Licenses of the software it uses",
                               action=self.show_licenses, chevron=True),
                ]),
            ],
        }
        panes["Appearance"].append(self.ambient_group(values))
        panes["Content & Discovery"].insert(2, self.metadata_group(values))
        panes["Content & Discovery"].insert(3, self.local_group(values))
        panes["Playback"].insert(1, self.player_behaviour_group(values))
        panes["Playback"].insert(2, self.skipping_group(values))
        panes["Playback"].extend(self.smart_playback_groups(values))
        panes["Playback"].extend(self.home_theater_groups(values))
        # Rows are rebuilt with fresh values; keep "where you were" pointing at the new widget so
        # coming back from a sub-page still lands on the same row.
        remembered = self.last_focus.get("Settings")
        pane = hub.pane_of(remembered)
        index = hub.rows[pane].index(remembered) if pane is not None else None
        for name, groups in panes.items():
            hub.set_groups(name, groups)
        hub.show(hub.current)
        if pane is not None and index is not None and hub.rows.get(pane):
            self.last_focus["Settings"] = hub.rows[pane][min(index, len(hub.rows[pane]) - 1)]

    def player_behaviour_group(self, values: dict[str, object]) -> SettingGroup:
        stored = values.get("player")
        prefs = stored if isinstance(stored, PlaybackPrefs) else PlaybackPrefs()

        def cycle(name: str) -> Callable[[Gtk.Button], None]:
            return lambda _: self.save_setting(PLAYBACK_SETTING, prefs.cycled(name).dump())

        return SettingGroup("Player behaviour", [
            SettingRow("Seek step", "Left/Right jump; holding speeds up 3× and 6×",
                       f"{prefs.seek_s} s", action=cycle("seek_s")),
            SettingRow("Resume", "Continue where you stopped, or always start over",
                       prefs.resume, action=cycle("resume")),
            SettingRow("Watched at", "Progress that marks a video watched",
                       f"{prefs.watched_percent} %", action=cycle("watched_percent")),
            SettingRow("Next-episode countdown", "Seconds before the next episode starts",
                       f"{prefs.countdown_s} s", action=cycle("countdown_s")),
            SettingRow("Are you still watching?",
                       "Ask after this many episodes play on their own",
                       f"After {prefs.still_watching}" if prefs.still_watching else "Never",
                       action=cycle("still_watching")),
            SettingRow("Reconnect attempts", "Reopen the stream after a dropped connection",
                       str(prefs.retries) if prefs.retries else "Off",
                       action=cycle("retries")),
            SettingRow("Keep the screen awake", "No dimming, lock or sleep while a video plays",
                       switch=prefs.keep_awake, action=lambda _: self.save_setting(
                           PLAYBACK_SETTING, replace(prefs, keep_awake=not prefs.keep_awake
                                                     ).dump())),
        ])

    def subtitle_source_rows(self, values: dict[str, object]) -> list[SettingRow]:
        stored = values.get("subtitles")
        prefs = stored if isinstance(stored, SubtitlePrefs) else SubtitlePrefs()

        def store(updated: SubtitlePrefs) -> None:
            self.save_setting(SUBS_SETTING, updated.dump())

        secondaries = ["", *LANGUAGE_NAMES]
        current = secondaries.index(prefs.secondary) if prefs.secondary in secondaries else 0
        modes = list(HI_MODES)
        return [
            SettingRow("Online subtitles automatically",
                       "When the video has none in your languages, load the best match from "
                       "your subtitle addons", switch=prefs.auto,
                       action=lambda _: store(replace(prefs, auto=not prefs.auto))),
            SettingRow("Second subtitle language", "Shown at the top when the video has it",
                       language_name(prefs.secondary) if prefs.secondary else "Off",
                       action=lambda _: store(replace(prefs, secondary=secondaries[
                           (current + 1) % len(secondaries)]))),
            SettingRow("Hearing-impaired subtitles", "SDH lines describe sounds and speakers",
                       prefs.hearing_impaired, action=lambda _: store(replace(
                           prefs, hearing_impaired=modes[(modes.index(prefs.hearing_impaired) + 1)
                                                         % len(modes)]))),
            SettingRow("Forced subtitles only",
                       "When the audio is in your language, show only signs and foreign lines",
                       switch=prefs.forced,
                       action=lambda _: store(replace(prefs, forced=not prefs.forced))),
        ]

    def ambient_group(self, values: dict[str, object]) -> SettingGroup:
        stored = values.get("ambient")
        prefs = stored if isinstance(stored, AmbientPrefs) else AmbientPrefs()

        def store(**changes: object) -> Callable[[Gtk.Button], None]:
            return lambda _: self.save_setting(AMBIENT_SETTING, replace(prefs, **changes).dump())

        rows = [SettingRow("Ambient mode", "When nothing is pressed for a while: a slow "
                           "artwork slideshow, or a black screen for OLED TVs",
                           prefs.mode, action=store(mode=cycle(AMBIENT_MODES, prefs.mode)))]
        if prefs.mode != "Off":
            rows += [
                SettingRow("Start after", "Never while a video plays",
                           f"{prefs.timeout_min} min",
                           action=store(timeout_min=cycle(AMBIENT_TIMEOUTS, prefs.timeout_min))),
                SettingRow("Clock", "Shown on the ambient screen (moves on black)",
                           switch=prefs.clock, action=store(clock=not prefs.clock)),
            ]
            if prefs.mode == "Artwork":
                rows.append(SettingRow("Dim artwork", "Darker pictures, easier on the screen",
                                       switch=prefs.dim, action=store(dim=not prefs.dim)))
        return SettingGroup("Ambient mode", rows)

    def home_theater_groups(self, values: dict[str, object]) -> list[SettingGroup]:
        stored = values.get("av")
        av = stored if isinstance(stored, AVPrefs) else AVPrefs()

        def store(**changes: object) -> Callable[[Gtk.Button], None]:
            return lambda _: self.save_setting(AV_SETTING, replace(av, **changes).dump())

        display = [SettingRow(
            "Match refresh rate", "Switch the TV to the video's frame rate (23.976, 24, 25, "
            "50, 59.94, 60 Hz) and back after playback", switch=av.match_refresh,
            action=store(match_refresh=not av.match_refresh))] if self.afr.available() else []
        devices = values.get("audio_devices") or []
        device_names = ["", *[name for name, _ in devices]]
        device_label = dict(devices).get(av.audio_device, av.audio_device) or "System default"
        return [
            SettingGroup("Display", display),
            SettingGroup("Video", [
                SettingRow("Scaling", "Fast suits integrated graphics; Sharp needs a strong GPU",
                           av.scaling, action=store(scaling=cycle(list(SCALING), av.scaling))),
                SettingRow("Deinterlacing", "For interlaced TV recordings",
                           av.deinterlace, action=store(deinterlace=cycle(
                               list(DEINTERLACE), av.deinterlace))),
                SettingRow("HDR tone mapping", "How HDR video is converted for this SDR "
                           "picture", av.tone_mapping, action=store(
                               tone_mapping=cycle(list(TONE_MAPPING), av.tone_mapping))),
                SettingRow("Zoom", "Crop black borders on ultra-wide films",
                           f"{av.zoom} %" if av.zoom else "Off",
                           action=store(zoom=cycle(ZOOMS, av.zoom))),
            ]),
            SettingGroup("Audio", [
                SettingRow("Audio output", "Where the sound goes", device_label,
                           action=store(audio_device=cycle(device_names, av.audio_device))),
                SettingRow("Channels", "Stereo downmixes surround for TV speakers",
                           av.channels, action=store(channels=cycle(list(CHANNELS),
                                                                    av.channels))),
                *[SettingRow(f"Passthrough {name}",
                             "Send it untouched to a receiver that decodes it",
                             switch=code in av.passthrough,
                             action=lambda _, code=code: self.save_setting(
                                 AV_SETTING, av.toggled_passthrough(code).dump()))
                  for code, name in PASSTHROUGH.items()],
                SettingRow("Volume normalization", "Evens out loud action and quiet dialogue",
                           switch=av.normalize, action=store(normalize=not av.normalize)),
                SettingRow("Volume boost", "Above 100 % can distort", f"{av.boost} %",
                           action=store(boost=cycle(BOOSTS, av.boost))),
                SettingRow("Audio sync", "For every video; series offsets are added on top",
                           f"{av.audio_delay_ms:+d} ms" if av.audio_delay_ms else "0 ms",
                           action=store(audio_delay_ms=cycle(AUDIO_DELAYS, av.audio_delay_ms))),
            ]),
        ]

    def skipping_group(self, values: dict[str, object]) -> SettingGroup:
        stored = values.get("skip")
        prefs = stored if isinstance(stored, SkipPrefs) else SkipPrefs()

        def store(updated: SkipPrefs) -> None:
            self.save_setting(SKIP_SETTING, updated.dump())

        modes = list(SKIP_MODES)
        return SettingGroup("Intro, recap and credits", [
            SettingRow("Skip segments", "Button shows Skip intro; Automatic skips by itself",
                       prefs.mode, action=lambda _: store(replace(
                           prefs, mode=modes[(modes.index(prefs.mode) + 1) % len(modes)]))),
            SettingRow("Online timestamps",
                       "IntroDB (IMDb titles) and AniSkip (MyAnimeList ids); "
                       "chapter markers are always used",
                       switch=prefs.online,
                       action=lambda _: store(replace(prefs, online=not prefs.online))),
            SettingRow("Skip credits and endings", "Also offer to skip end credits",
                       switch=prefs.credits,
                       action=lambda _: store(replace(prefs, credits=not prefs.credits))),
        ])

    def smart_playback_groups(self, values: dict[str, object]) -> list[SettingGroup]:
        smart = values.get("smart")
        prefs = smart if isinstance(smart, StreamPrefs) else StreamPrefs()

        def store(updated: StreamPrefs) -> None:
            self.save_setting(SMART_SETTING, updated.dump())

        def cycle(name: str) -> Callable[[Gtk.Button], None]:
            return lambda _: store(prefs.cycled(name))

        def flip(name: str) -> Callable[[Gtk.Button], None]:
            return lambda _: store(replace(prefs, **{name: not getattr(prefs, name)}))

        def words(name: str, heading: str) -> Callable[[Gtk.Button], None]:
            def edit(button: Gtk.Button) -> None:
                def save(text: str) -> None:
                    self.close_popover()
                    store(StreamPrefs.load({**prefs.dump(), name: text}))

                body, focus = name_editor(", ".join(getattr(prefs, name)), save,
                                          placeholder="Separate with commas", comma=True,
                                          symbols="-.+", max_length=300)
                self.show_popover(button, body, focus, title=heading,
                                  message="Matched in the stream's name and description, "
                                          "ignoring case. Leave empty for none.")
            return edit

        def listed(name: str) -> str:
            return ", ".join(getattr(prefs, name)) or "None"

        return [
            SettingGroup("Smart playback", [
                SettingRow("Stream selection",
                           "Automatic plays the best match; Manual lets you choose",
                           prefs.mode, icon="starred-symbolic", action=cycle("mode")),
                SettingRow("Preferred resolution", "Closest below it wins over anything above",
                           prefs.resolution, action=cycle("resolution")),
                SettingRow("Video codec", "Preferred codec when the addon names it",
                           prefs.codec, action=cycle("codec")),
                SettingRow("HDR format", "SDR, HDR10, HDR10+ or Dolby Vision when named",
                           prefs.hdr, action=cycle("hdr")),
                SettingRow("Audio format", "Stereo, 5.1, 7.1 or Atmos when named",
                           prefs.audio, action=cycle("audio")),
                SettingRow("Prefer cached streams", "Debrid streams marked cached or instant",
                           switch=prefs.prefer_cached, action=flip("prefer_cached")),
                SettingRow("Addon order first",
                           "Installed addon order beats quality (reorder in Addons)",
                           switch=prefs.addon_first, action=flip("addon_first")),
                SettingRow("Remember last source",
                           "Prefer the addon and release group that last played this title",
                           switch=prefs.remember, action=flip("remember")),
                SettingRow("Wait for addons", "How long Automatic waits before choosing",
                           f"{prefs.wait_s} s", action=cycle("wait_s")),
                SettingRow("Automatic attempts", "Streams tried before asking you to choose",
                           str(prefs.attempts), action=cycle("attempts")),
            ]),
            SettingGroup("Stream filters", [
                SettingRow("Minimum size", "Streams smaller than this are skipped",
                           size_label(prefs.min_gb), action=cycle("min_gb")),
                SettingRow("Maximum size", "Streams larger than this are skipped",
                           size_label(prefs.max_gb), action=cycle("max_gb")),
                SettingRow("Preferred release groups", "", listed("preferred_groups"),
                           action=words("preferred_groups", "Preferred release groups")),
                SettingRow("Excluded release groups", "", listed("excluded_groups"),
                           action=words("excluded_groups", "Excluded release groups")),
                SettingRow("Preferred keywords", "", listed("preferred_keywords"),
                           action=words("preferred_keywords", "Preferred keywords")),
                SettingRow("Excluded keywords", "", listed("excluded_keywords"),
                           action=words("excluded_keywords", "Excluded keywords")),
            ]),
        ]

    def system_facts(self, addon_count: int) -> list[tuple[str, str]]:
        """What the diagnostics show and export. Runs on a worker (vainfo, folder sizes)."""
        if not getattr(self, "vaapi_info", ""):
            self.vaapi_info = diagnostics.vaapi()
        try:
            import mpv  # the vendored python-mpv; loads libmpv

            api = mpv._mpv_client_api_version()
            libmpv = f"client API {api >> 16}.{api & 0xFFFF}" if isinstance(api, int) else str(api)
        except Exception:
            libmpv = "Unknown"
        cache = self.images.directory.parent
        return [
            ("Operating system", diagnostics.os_name()),
            ("xCinemaLab", f"{VERSION} ({(build_commit() or 'unknown')[:7]})"),
            ("GTK", f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}."
                    f"{Gtk.get_micro_version()} · libadwaita {Adw.get_major_version()}."
                    f"{Adw.get_minor_version()}"),
            ("libmpv", getattr(self, "mpv_version", "") or libmpv),
            ("Display server", diagnostics.display_server()),
            ("Renderer", os.environ.get("GSK_RENDERER") or "GTK default"),
            ("Hardware video decoding", self.vaapi_info),
            ("Refresh rates", self.afr.describe()),
            ("Database", diagnostics.human(diagnostics.size(self.database.path))),
            ("Artwork cache", diagnostics.human(diagnostics.size(self.images.directory))),
            ("Metadata cache", diagnostics.human(diagnostics.size(cache / "meta"))),
            ("Installed addons", str(addon_count)),
        ]

    def audio_devices(self) -> list[tuple[str, str]]:
        """(mpv device name, description) from libmpv, probed once. Runs on a worker."""
        if getattr(self, "audio_device_list", None) is None:
            self.audio_device_list = []
            try:
                import mpv

                probe = mpv.MPV(vo="null", video="no", audio="no")
                try:
                    devices = probe._get_property("audio-device-list") or []
                finally:
                    probe.terminate()
                self.audio_device_list = [
                    (str(item["name"]), str(item.get("description") or item["name"]))
                    for item in devices if isinstance(item, dict) and item.get("name")
                    and item.get("name") != "auto"]
            except Exception:
                log.info("Could not list audio devices", exc_info=True)
        return self.audio_device_list

    def sync_now(self) -> None:
        profile = self.active_profile
        if profile is None:
            return
        self.notify("Syncing Trakt…")
        self.trakt.sync(profile, finished=self.load_settings_values)

    def remember_last_profile(self, profile_id: int) -> None:
        path = self.startup_file()
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        data["last"] = profile_id
        try:
            path.write_text(json.dumps(data))
        except OSError:
            pass

    def startup_mode(self) -> str:
        try:
            data = json.loads(self.startup_file().read_text())
        except (OSError, ValueError):
            return "Ask"
        return "Last" if isinstance(data, dict) and data.get("mode") == "Last" else "Ask"

    def set_startup_mode(self, mode: str) -> None:
        def store() -> None:
            path = self.startup_file()
            try:
                data = json.loads(path.read_text())
            except (OSError, ValueError):
                data = {}
            data = data if isinstance(data, dict) else {}
            data["mode"] = mode
            path.write_text(json.dumps(data))

        self.run_db(store, lambda _: self.load_settings_values())

    def save_lock(self, lock: parental.Lock) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def saved(_: None) -> None:
            self.profile_lock = lock
            parental.set_current(lock)
            self.home_dirty = True
            self.load_settings_values()

        self.run_db(lambda: profile.set_setting(parental.SETTING, lock.dump()), saved)

    def guarded(self, anchor: Gtk.Widget, change: Callable[[], None]) -> None:
        """Changes to the profile's protection need its PIN (when it has one)."""
        if self.profile_lock.pin:
            self.ask_pin(anchor, "Enter this profile's PIN", self.profile_lock.pin, change)
        else:
            change()

    def set_pin(self, anchor: Gtk.Widget) -> None:
        def entered(pin: str) -> None:
            if not parental.valid_pin(pin):
                self.notify("A PIN has 4 to 8 digits.")
                return
            self.close_popover()
            future = self.browse_worker.submit(parental.hash_pin, pin)
            future.add_done_callback(lambda done: GLib.idle_add(lambda: self.save_lock(
                replace(self.profile_lock, pin=done.result())) or GLib.SOURCE_REMOVE))
            self.notify("PIN saved.")

        def ask() -> None:
            body, focus = pin_pad(entered)
            self.show_popover(anchor, body, focus, title="New PIN",
                              message="4 to 8 digits. Needed to open this profile.")

        self.guarded(anchor, ask)

    def protection_rows(self, values: dict[str, object]) -> list[SettingRow]:
        lock = self.profile_lock
        limits, unrated = list(parental.LIMITS), list(parental.UNRATED)
        rows = [
            SettingRow("PIN", "Needed to open this profile",
                       "Set" if lock.pin else "None", icon="dialog-password-symbolic",
                       action=self.set_pin),
        ]
        if lock.pin:
            rows += [
                SettingRow("Remove PIN", "", action=lambda button: self.guarded(
                    button, lambda: self.save_lock(replace(lock, pin="",
                                                           settings_locked=False)))),
                SettingRow("Protect Settings", "Settings also need the PIN",
                           switch=lock.settings_locked, action=lambda button: self.guarded(
                               button, lambda: self.save_lock(replace(
                                   lock, settings_locked=not lock.settings_locked)))),
            ]
        rows += [
            SettingRow("Age limit", "Titles rated above it can't be opened or played",
                       parental.LIMIT_LABELS[lock.limit], action=lambda button: self.guarded(
                           button, lambda: self.save_lock(replace(
                               lock, limit=limits[(limits.index(lock.limit) + 1)
                                                  % len(limits)])))),
        ]
        if lock.kids:
            rows.append(SettingRow(
                "Titles without a rating", "Many addons don't send ratings; Block hides them",
                lock.unrated, action=lambda button: self.guarded(button, lambda: self.save_lock(
                    replace(lock, unrated=unrated[(unrated.index(lock.unrated) + 1)
                                                  % len(unrated)])))))
        rows.append(SettingRow(
            "At startup", "Ask who's watching, or open the last profile",
            "Open last profile" if values.get("startup") == "Last" else "Ask who's watching",
            action=lambda _: self.set_startup_mode(
                "Ask" if values.get("startup") == "Last" else "Last")))
        return rows

    def enrich_details(self, view: DetailsView) -> None:
        """Add TMDB extras (rating, certification, directors, logo…) when a key is set."""
        prefs = self.metadata_prefs
        if not prefs.tmdb_key:
            return
        meta = dict(view.meta)

        def done(future: Future) -> bool:
            if self.details is not view or self.closed:
                return GLib.SOURCE_REMOVE
            error = future.exception()
            if error is not None:
                if isinstance(error, MetadataError):
                    log.info("TMDB: %s", error)
                return GLib.SOURCE_REMOVE
            extra = future.result()
            if extra:
                view.meta = merge(view.meta, extra, prefs.artwork)
                view.render_hero()
                if not parental.visible(view.meta):  # a rating TMDB knows can still block
                    view.play_button.set_sensitive(False)
                    view.message("This title is above this profile's age limit.")
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(self.tmdb.enrich, prefs.tmdb_key, meta.get("type", ""),
                                  str(meta.get("id", ""))).add_done_callback(
            lambda future: GLib.idle_add(done, future))

    def metadata_group(self, values: dict[str, object]) -> SettingGroup:
        stored = values.get("metadata")
        prefs = stored if isinstance(stored, MetadataPrefs) else MetadataPrefs()

        def store(updated: MetadataPrefs) -> None:
            self.metadata_prefs = updated
            self.save_setting(METADATA_SETTING, updated.dump())

        def edit(button: Gtk.Button) -> None:
            def save(text: str) -> None:
                if not valid_key(text):
                    self.notify("That doesn't look like a TMDB key or read access token.")
                    return
                self.close_popover()
                store(replace(prefs, tmdb_key=text.strip()))

            body, focus = name_editor("", save, placeholder="TMDB API key", comma=False,
                                      symbols="-._", max_length=512)
            self.show_popover(button, body, focus, title="TMDB key",
                              message="Free from themoviedb.org → Settings → API. Long keys are "
                                      "easier with Set up from phone.")

        rows = [SettingRow("TMDB", "Optional: ratings, age ratings, logos, directors and "
                           "studios from The Movie Database", prefs.masked,
                           icon="dialog-password-symbolic", action=edit)]
        if prefs.tmdb_key:
            rows += [
                SettingRow("Remove TMDB key", "", action=lambda _: store(
                    replace(prefs, tmdb_key=""))),
                SettingRow("Artwork", "Whose backdrops and logos come first", prefs.artwork,
                           action=lambda _: store(replace(prefs, artwork=cycle(
                               ARTWORK, prefs.artwork)))),
            ]
        return SettingGroup("Metadata", rows)

    def sync_local_addon(self, profile: ProfileData) -> None:
        """Keep the built-in addon installed with the current link and catalogs (worker)."""
        if self.local is None:
            return
        info = local_source.manifest(self.local_config)
        url = self.local.url
        installed = next((addon for addon in profile.list_addons()
                          if (stored_manifest(addon) or {}).get("id") == info["id"]), None)
        if installed is None:
            if self.local_config.active:
                profile.install_addon(url, json.dumps(info))
        elif installed.url != url:
            profile.replace_addon(installed.url, url, json.dumps(info))
        else:
            profile.update_addon_manifest(installed, json.dumps(info))
        GLib.idle_add(self.local_changed)

    def report_jellyfin(self, event: str, item: Progress) -> None:
        """Mirror start/pause/stop to Jellyfin for its own items (off the main thread)."""
        local = self.local
        if local is None or not item.video_id.startswith(local_source.PREFIX_JELLYFIN):
            return
        cache = self.jellyfin_items

        def job() -> None:
            known = cache.get(item.video_id, "")
            resolved = local.report(event, item.type, item.video_id, item.position_s, known)
            if resolved:
                cache[item.video_id] = resolved

        self.browse_worker.submit(job)

    def local_changed(self) -> bool:
        self.home_dirty = True
        if self.discover is not None:
            self.discover.loaded = False
        return GLib.SOURCE_REMOVE

    def save_local(self, config: local_source.Config, note: str = "") -> None:
        profile = self.active_profile
        if profile is None:
            return

        def job() -> None:
            profile.set_setting(local_source.SETTING, config.dump())
            self.local_config = config
            self.sync_local_addon(profile)

        def done(_: None) -> None:
            if note:
                self.notify(note)
            self.load_settings_values()

        self.run_db(job, done)

    def local_group(self, values: dict[str, object]) -> SettingGroup:
        config = self.local_config
        if self.local is None:
            return SettingGroup("Local media and Jellyfin", [])
        jellyfin = config.jellyfin
        rows = [
            SettingRow("Media folders", "Your own video files, including mounted SMB/NFS shares",
                       f"{len(config.folders)} folder{'s' if len(config.folders) != 1 else ''}"
                       if config.folders else "None", icon="folder-videos-symbolic",
                       action=self.edit_folders, chevron=True),
            SettingRow("Jellyfin", "Browse and play your Jellyfin libraries",
                       f"{jellyfin.get('user', 'Signed in')} on {urlsplit(jellyfin['server']).hostname}"
                       if jellyfin else "Not connected", icon="network-server-symbolic",
                       action=self.edit_jellyfin, chevron=True),
        ]
        return SettingGroup("Local media and Jellyfin", rows)

    def edit_folders(self, anchor: Gtk.Widget) -> None:
        config = self.local_config
        items: list[Gtk.Button] = []
        for folder in config.folders:
            items.append(dialog_button(f"Remove {folder}", lambda folder=folder: (
                self.close_popover(), self.save_local(local_source.Config(
                    [item for item in config.folders if item != folder], config.jellyfin),
                    "Folder removed."))[-1], menu=True))
        home = Path.home()
        for folder in (home / "Videos", Path("/media"), Path("/mnt")):
            if folder.is_dir() and str(folder) not in config.folders:
                items.append(dialog_button(f"Add {folder}", lambda folder=folder: (
                    self.close_popover(), self.save_local(local_source.Config(
                        [*config.folders, str(folder)], config.jellyfin),
                        "Folder added."))[-1], menu=True))

        def typed(text: str) -> None:
            path = os.path.expanduser(text.strip())
            if not os.path.isdir(path):
                self.notify("That folder doesn't exist.")
                return
            self.close_popover()
            self.save_local(local_source.Config([*config.folders, path], config.jellyfin),
                            "Folder added.")

        def other() -> None:
            body, focus = name_editor("", typed, placeholder="/path/to/folder", symbols="/-._~",
                                      max_length=300)
            self.show_popover(anchor, body, focus, title="Add a folder")

        items.append(dialog_button("Type a folder…", other, menu=True))
        self.show_popover(anchor, menu_list(items), items[0], title="Media folders",
                          message="Files named like Show.S01E02 become series; others "
                                  "movies. Subtitles next to a file are found too.")

    def edit_jellyfin(self, anchor: Gtk.Widget) -> None:
        config = self.local_config
        if config.jellyfin:
            cancel = dialog_button("Cancel", self.close_popover)
            self.show_popover(anchor, action_row([cancel, dialog_button(
                "Sign out", lambda: (self.close_popover(), self.save_local(local_source.Config(
                    config.folders, {}), "Signed out of Jellyfin."))[-1], destructive=True)]),
                cancel, title="Jellyfin", message=f"Signed in as {config.jellyfin.get('user', 'your user')}.")
            return
        answers: dict[str, str] = {}

        def ask(field: str, title: str, placeholder: str, symbols: str) -> None:
            def save(text: str) -> None:
                answers[field] = text.strip()
                self.close_popover()
                step()

            body, focus = name_editor("", save, placeholder=placeholder, symbols=symbols,
                                      max_length=200)
            self.show_popover(anchor, body, focus, title=title,
                              message="Easier from your phone: Set up from phone.")

        def step() -> None:
            if "server" not in answers:
                ask("server", "Jellyfin server", "http://192.168.1.10:8096", ":/.-_")
            elif "user" not in answers:
                ask("user", "Jellyfin user name", "User", ".-_@")
            elif "password" not in answers:
                ask("password", "Jellyfin password", "Password", ".-_@!#$%&*+=?")
            else:
                self.jellyfin_sign_in(answers["server"], answers["user"], answers["password"])

        step()

    def jellyfin_sign_in(self, server: str, user: str, password: str) -> None:
        if self.local is None:
            return
        local = self.local
        server = server if "://" in server else "http://" + server

        def job() -> None:
            account = local_source.jellyfin_sign_in(local.session, server, user, password,
                                                    local.device_id, VERSION)
            config = local_source.Config(self.local_config.folders, account)
            profile = self.active_profile
            if profile is not None:
                profile.set_setting(local_source.SETTING, config.dump())
                self.local_config = config
                self.sync_local_addon(profile)

        def finished(future: Future) -> bool:
            error = future.exception()
            if isinstance(error, local_source.JellyfinError):
                self.notify(str(error))
            elif error is not None:
                self.notify("Couldn't sign in to Jellyfin.")
            else:
                self.notify("Connected to Jellyfin. Its rows appear on Home.")
                self.load_settings_values()
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(job).add_done_callback(
            lambda future: GLib.idle_add(finished, future))

    def start_phone_setup(self, anchor: Gtk.Widget) -> None:
        self.stop_phone_setup()
        installed = [str(name) for _, name, _, _ in self.settings_values.get("addon_list") or []]
        try:
            phone = PhoneSetup(lambda changes: GLib.idle_add(self.phone_changes, changes),
                               installed)
        except OSError as error:
            self.notify(f"Couldn't start the setup page: {error.strerror or error}")
            return
        if phone.server.server_address[0] == "127.0.0.1":
            phone.server.server_close()
            self.notify("This PC isn't on a network, so a phone can't reach it.")
            return
        phone.start()
        self.phone = phone
        GLib.timeout_add_seconds(10 * 60, self.stop_phone_setup_if, phone)

        def ready(future: Future) -> bool:
            if self.phone is not phone:
                return GLib.SOURCE_REMOVE
            png = future.result() if future.exception() is None else None
            size = layout.current
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(14))
            if png:
                body.append(qr_picture(png))
            body.append(Gtk.Label(label=phone.url.split("?")[0], css_classes=["dialog-message"],
                                  selectable=False))
            close = dialog_button("Done", self.close_popover)
            body.append(action_row([close]))
            self.show_popover(anchor, body, close, title="Set up from phone",
                              message="Scan with a phone on the same Wi-Fi. The page works for "
                                      "10 minutes and only on your home network. It's plain "
                                      "HTTP, so use it only on a network you trust.")
            if self.popover is not None:
                self.popover.connect("closed", lambda *_: self.stop_phone_setup_if(phone))
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(qr_png, phone.url).add_done_callback(
            lambda future: GLib.idle_add(ready, future))

    def stop_phone_setup_if(self, phone: PhoneSetup) -> bool:
        if self.phone is phone:
            self.stop_phone_setup()
        return GLib.SOURCE_REMOVE

    def stop_phone_setup(self) -> None:
        phone, self.phone = self.phone, None
        if phone is not None:
            self.browse_worker.submit(phone.stop)

    def phone_changes(self, changes: Changes) -> bool:
        """Changes typed on the phone: shown on the TV, applied only after OK here."""
        self.stop_phone_setup()
        profile = self.active_profile
        if profile is None or self.closed:
            return GLib.SOURCE_REMOVE
        self.close_popover()

        def apply() -> None:
            self.close_popover()

            def job() -> list[str]:
                problems = []
                for url in changes.addons:
                    try:
                        link = manifest_url(url)
                        manifest = self.addon_client.fetch_manifest(link)
                        if duplicate(profile.list_addons(), manifest, link) is not None:
                            problems.append(f"{manifest['name']} is already installed")
                            continue
                        profile.install_addon(link, json.dumps(manifest))
                    except AddonError as error:
                        problems.append(str(error))
                if changes.audio_languages:
                    profile.set_setting("alang", changes.audio_languages)
                if changes.subtitle_languages:
                    profile.set_setting("slang", changes.subtitle_languages)
                for folder in changes.folders:
                    path = os.path.expanduser(folder)
                    if not os.path.isdir(path):
                        problems.append(f"{folder} isn't a folder on this PC")
                    elif path not in self.local_config.folders:
                        self.local_config = local_source.Config(
                            [*self.local_config.folders, path], self.local_config.jellyfin)
                if changes.jellyfin_server and self.local is not None:
                    try:
                        account = local_source.jellyfin_sign_in(
                            self.local.session, changes.jellyfin_server, changes.jellyfin_user,
                            changes.jellyfin_password, self.local.device_id, VERSION)
                        self.local_config = local_source.Config(self.local_config.folders,
                                                                account)
                    except local_source.JellyfinError as error:
                        problems.append(str(error))
                if changes.folders or changes.jellyfin_server:
                    profile.set_setting(local_source.SETTING, self.local_config.dump())
                    self.sync_local_addon(profile)
                if changes.tmdb_key:
                    current = MetadataPrefs.load(profile.get_setting(METADATA_SETTING))
                    updated = replace(current, tmdb_key=changes.tmdb_key)
                    profile.set_setting(METADATA_SETTING, updated.dump())
                    self.metadata_prefs = updated
                if changes.resolution:
                    smart = StreamPrefs.load(profile.get_setting(SMART_SETTING))
                    profile.set_setting(SMART_SETTING, {**smart.dump(),
                                                        "resolution": changes.resolution})
                return problems

            def done(problems: list[str]) -> None:
                self.home_dirty = True
                self.load_settings_values()
                self.notify("Applied from your phone." if not problems
                            else "Applied, except: " + "; ".join(problems))

            self.run_db(job, done)

        lines = changes.summary()
        anchor = self.page_focus() or self.rail_button("Home")
        cancel = dialog_button("Cancel", self.close_popover)
        self.show_popover(anchor, action_row([cancel, dialog_button("Apply", apply)]), cancel,
                          title="Apply changes from your phone?", message="\n".join(lines))
        return GLib.SOURCE_REMOVE

    def check_updates(self, manual: bool = False) -> None:
        profile = self.active_profile
        if profile is None:
            return
        if manual:
            self.update_status = "Checking…"
            self.render_settings()

        def job() -> updates.Release | None:
            release = updates.latest()
            stored = profile.get_setting(updates.SETTING)
            data = dict(stored) if isinstance(stored, dict) else {}
            data["last"] = time.time()
            profile.set_setting(updates.SETTING, data)
            return release

        def done(release: updates.Release | None) -> None:
            newer = release is not None and updates.newer(release.version, VERSION)
            self.update_release = release if newer else None
            self.update_status = (f"{release.version} available" if newer
                                  else "Up to date")
            if newer:
                self.notify(f"xCinemaLab {release.version} is available. "
                            "See Settings → About.")
            elif manual:
                self.notify("xCinemaLab is up to date.")
            if self.active_profile is not None:
                self.render_settings()

        def failed(_error: str) -> None:
            self.update_status = "Couldn't reach GitHub"
            if manual:
                self.notify("Couldn't check for updates. Check the internet connection.")
                self.render_settings()

        def run() -> None:
            future = self.browse_worker.submit(job)

            def finish(_: Future) -> bool:
                if future.exception() is not None:
                    failed(str(future.exception()))
                else:
                    done(future.result())
                return GLib.SOURCE_REMOVE

            future.add_done_callback(lambda _: GLib.idle_add(finish, future))

        run()

    def text_dialog(self, anchor: Gtk.Widget, heading: str, text: str, message: str = "") -> None:
        size = layout.current
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(16))
        label = Gtk.Label(label=text, xalign=0, wrap=True, selectable=False,
                          css_classes=["dialog-message"])
        scroll = Gtk.ScrolledWindow(propagate_natural_height=True,
                                    max_content_height=size.px(560),
                                    min_content_width=size.px(760))
        scroll.set_child(label)
        body.append(scroll)
        close = dialog_button("Done", self.close_popover)
        body.append(action_row([close]))
        self.show_popover(anchor, body, close, title=heading, message=message)

    def show_release_notes(self, anchor: Gtk.Widget) -> None:
        release = self.update_release
        if release is not None:
            self.text_dialog(anchor, f"xCinemaLab {release.version}",
                             release.notes or "No release notes were published.")

    def show_update_help(self, anchor: Gtk.Widget) -> None:
        self.text_dialog(anchor, "How to update", updates.INSTALL_COMMAND,
                         message="Run this on the HTPC in a terminal (it asks for your "
                                 "password), then restart xCinemaLab. Your profiles, addons "
                                 "and settings are kept.")

    def show_licenses(self, anchor: Gtk.Widget) -> None:
        self.text_dialog(anchor, "Open-source components", "\n".join([
            "GTK 4, libadwaita, PyGObject — LGPL-2.1-or-later",
            "libmpv (mpv) — GPL-2.0-or-later; LGPL-2.1-or-later when built that way",
            "python-mpv — GPL-2.0-or-later or LGPL-2.1-or-later",
            "Requests — Apache-2.0",
            "libcec — GPL-2.0-or-later",
            "qrencode — LGPL-2.1-or-later",
            "IntroDB timestamps — ODbL",
            "",
            "xCinemaLab's own license hasn't been chosen by its owner yet.",
        ]))

    def export_diagnostics(self) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def job() -> Path:
            facts = self.system_facts(len(profile.list_addons()))
            path = Path.home() / "xcinemalab-diagnostics.txt"
            path.write_text(diagnostics.report(facts, log_path()))
            return path

        self.run_db(job, lambda path: self.notify(f"Diagnostics saved to {path}"))

    def save_setting(self, key: str, value: object) -> None:
        profile = self.active_profile
        if profile is None:
            return
        self.run_db(lambda: profile.set_setting(key, value), lambda _: self.load_settings_values())

    def enter_settings_category(self, name: str) -> None:
        """OK on a category moves focus into its pane."""
        self.settings_hub.show(name)
        row = self.settings_hub.entry_row(name)
        if row is not None:
            row.grab_focus()

    def clear_image_cache(self, anchor: Gtk.Widget) -> None:
        self.confirm(anchor, "Clear image cache?", "Clear", self.remove_cached_images,
                     detail="Posters and backdrops download again when they are shown.")

    def clear_metadata_cache(self) -> None:
        self.close_popover()
        self.run_db(self.addon_client.clear_disk_cache,
                    lambda _: self.notify("Metadata cache cleared."))

    def remove_cached_images(self) -> None:
        self.close_popover()
        self.run_db(self.images.clear, lambda _: self.notify("Image cache cleared."))

    def open_addons(self, *, selected: int | None = None, install: bool = False) -> None:
        """Open the Addons page; optionally focus one addon or open the install dialog."""
        self.addon_editor_pending = install
        self.addon_selected = selected
        self.open_section("Addons")

    def render_addons(self, addons: list[Addon], note: str = "", *,
                      retry: Callable[[], None] | None = None,
                      selected: int | None = None, loading: bool = False,
                      action: str = "Edit") -> None:
        """Header (count, Refresh, Delete all, Add Addon) above one panel listing the addons.

        Remote: a grid. Row 0 is the header buttons, then one row of buttons per addon.
        """
        size = layout.current
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(22))
        header = Gtk.Box(spacing=size.px(12))
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(4), hexpand=True)
        body.add_css_class("panel-shell")
        heading = Gtk.Label(label="Addons", xalign=0)
        heading.add_css_class("pane-title")
        titles.append(heading)
        count = len(addons)
        summary = note or (f"{count} addon{'s' if count != 1 else ''} installed" if count
                           else "No addons installed.")
        subtitle = Gtk.Label(label=summary, xalign=0, wrap=True)
        subtitle.add_css_class("pane-subtitle")
        titles.append(subtitle)
        header.append(titles)
        refresh = self.button("Refresh", self.refresh_addons)
        check = self.button("Check", self.check_addons)
        delete_all = self.button("Delete all", self.confirm_delete_all_addons)
        delete_all.add_css_class("destructive-text")
        add = self.button("Add Addon", self.edit_addon_url)
        add.add_css_class("primary-button")
        header_buttons = [refresh, check, delete_all, add]
        if retry is not None:
            again = self.button("Retry", retry)
            header_buttons.insert(0, again)
        for button in header_buttons:
            button.add_css_class("small-button")
            button.set_valign(Gtk.Align.START)
            header.append(button)
        body.append(header)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.add_css_class("addon-list")
        rows: list[list[Gtk.Button]] = [header_buttons]
        focus: Gtk.Widget = header_buttons[0] if retry is not None else add
        for index, addon in enumerate(addons):
            row, buttons = self.addon_row(addon, index, count)
            panel.append(row)
            rows.append(buttons)
            if addon.id == selected:
                focus = next((button for button in buttons if button.get_label() == action),
                             buttons[0])
                self.addon_selected = None
        if loading:
            panel.append(skeleton())
        scroll = ScrollBody(panel)
        body.append(scroll)
        if loading:
            for button in (refresh, check, delete_all, add):
                button.set_sensitive(False)
            rows = [[self.button("Back", self.handle_back)]]
            header.append(rows[0][0])
            focus = rows[0][0]
        if not addons and not loading:
            delete_all.set_sensitive(False)
            rows[0] = [button for button in header_buttons if button.get_sensitive()]
        self.addon_rows = rows
        self.cards["Addons"] = [button for row in rows for button in row]
        self.last_focus["Addons"] = focus
        if "Addons" in self.pages:
            self.pages["Addons"].set_child(body)
            if self.section() == "Addons" and self.popover is None:
                focus.grab_focus()
            if self.section() == "Addons" and self.addon_editor_pending and not loading:
                self.addon_editor_pending = False
                self.edit_addon_url()
        else:
            page = Adw.NavigationPage.new(body, "Addons")
            page.set_tag("Addons")
            page.add_css_class("panel-page")
            self.pages["Addons"] = page
            self.nav.add(page)

    def addon_row(self, addon: Addon, index: int, count: int) -> tuple[Gtk.Box, list[Gtk.Button]]:
        """● Name / url on the left; Edit, Disable, Delete, Up, Down on the right."""
        size = layout.current
        name = addon_name(addon)
        row = Gtk.Box(spacing=size.px(14))
        row.add_css_class("addon-row")
        dot = Gtk.Label(label="●", valign=Gtk.Align.START)
        dot.add_css_class("addon-dot")
        dot.add_css_class("on" if addon.enabled else "off")
        row.append(dot)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(4), hexpand=True)
        title_label = Gtk.Label(label=name, xalign=0)
        title_label.add_css_class("addon-name")
        text.append(title_label)
        # Configured links can hold API keys or debrid tokens: show only the host.
        link = Gtk.Label(label=display_url(addon.url), xalign=0,
                         ellipsize=Pango.EllipsizeMode.MIDDLE)
        link.add_css_class("addon-url")
        text.append(link)
        if addon.id in self.addon_health:
            health = Gtk.Label(label=self.addon_health[addon.id], xalign=0, wrap=True)
            health.add_css_class("addon-url")
            text.append(health)
        if not addon.enabled:
            state = Gtk.Label(label="Disabled", xalign=0)
            state.add_css_class("addon-url")
            text.append(state)
        row.append(text)

        def apply(change: Callable[[ProfileData], None], action: str,
                  selected: int | None = addon.id) -> None:
            self.close_popover()
            self.change_addons(change, selected=selected, action=action, quiet=True)

        buttons = [
            self.button("Edit", lambda: self.edit_addon_url(addon.url, replace=addon)),
            self.button("Disable" if addon.enabled else "Enable",
                        lambda: apply(lambda profile: profile.toggle_addon(addon.id),
                                      "Enable" if addon.enabled else "Disable")),
            self.button("Delete", lambda: self.confirm(
                delete, f"Remove {name}?", "Remove",
                lambda: apply(lambda profile: profile.delete_addon(addon.url), "Edit", None))),
            self.button("Up", lambda: apply(lambda profile: profile.move_addon(addon.id, -1), "Up")),
            self.button("Down", lambda: apply(lambda profile: profile.move_addon(addon.id, 1),
                                              "Down")),
        ]
        delete = buttons[2]
        buttons[3].set_sensitive(index > 0)
        buttons[4].set_sensitive(index < count - 1)
        configure = configure_url(stored_manifest(addon), addon.url)
        if configure:
            buttons.append(self.button("Configure", lambda: self.show_configure(
                buttons[-1], name, configure)))
        for button in buttons:
            button.add_css_class("small-button")
            button.set_valign(Gtk.Align.CENTER)
            row.append(button)
        return row, [button for button in buttons if button.get_sensitive()]

    def refresh_addons(self) -> None:
        """Fetch every addon's manifest again (new catalogs, versions, names)."""
        def change(profile: ProfileData) -> None:
            failed = 0
            for addon in profile.list_addons():
                try:
                    manifest = self.addon_client.fetch_manifest(addon.url)
                except AddonError:
                    failed += 1
                    continue
                profile.put_addon(addon.url, json.dumps(manifest), addon.position, addon.enabled)
            if failed:
                raise AddonError(f"{failed} addon{'s' if failed != 1 else ''} could not be "
                                 "refreshed. The others are up to date.")

        self.change_addons(change, note="Refreshing addons…")

    def check_addons(self) -> None:
        """Fetch every addon's manifest fresh and show whether it works and how fast."""
        profile = self.active_profile
        if profile is None:
            return

        def job() -> tuple[list[Addon], dict[int, str]]:
            addons = profile.list_addons()
            results = list(self.browse_worker.map(
                lambda addon: self.addon_client.check(addon.url), addons))
            return addons, {addon.id: health.label for addon, health in zip(addons, results)}

        def done(result: tuple[list[Addon], dict[int, str]]) -> None:
            addons, health = result
            self.addon_health = health
            working = sum(label.startswith("Working") for label in health.values())
            self.render_addons(addons, f"{working} of {len(addons)} addons working",
                               action="Check")

        self.render_addons([], "Checking addons…", loading=True)
        self.run_addon_job(job, done, lambda error: self.render_addons([], error,
                                                                       retry=self.load_addons))

    def show_configure(self, anchor: Gtk.Widget, name: str, url: str) -> None:
        """The addon's settings page opens on a phone through a QR code."""
        def ready(future: Future) -> bool:
            png = future.result() if future.exception() is None else None
            if self.section() != "Addons":
                return GLib.SOURCE_REMOVE
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=layout.current.px(16))
            if png:
                body.append(qr_picture(png))
            close = dialog_button("Done", self.close_popover)
            body.append(action_row([close]))
            self.show_popover(anchor, body, close, title=f"Configure {name}",
                              message="Scan with your phone and change the settings there. Then "
                                      "copy the new install link and use Edit on this addon.")
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(qr_png, url).add_done_callback(
            lambda future: GLib.idle_add(ready, future))

    def confirm_delete_all_addons(self) -> None:
        def delete_all() -> None:
            self.close_popover()
            self.change_addons(lambda profile: profile.delete_all_addons())

        anchor = self.page_focus() or self.rail_button("Settings")
        self.confirm(anchor, "Delete all addons?", "Delete all", delete_all,
                     detail="Every addon is removed from this profile, including Cinemeta.")

    def run_addon_job(self, job: Callable[[], Result], done: Callable[[Result], None],
                      failed: Callable[[str], None]) -> None:
        profile = self.active_profile

        def finish(future: Future[Result]) -> bool:
            if (self.closed or self.addon_job is not future or self.active_profile is not profile
                    or self.section() != "Addons"):
                return GLib.SOURCE_REMOVE
            try:
                result = future.result()
            except AddonError as error:
                failed(str(error))
            except Exception:
                log.exception("Addon operation failed")
                failed("Could not update addons.")
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        if self.addon_job is not None:
            self.addon_job.cancel()
        self.addon_job = self.addon_worker.submit(job)
        self.addon_job.add_done_callback(lambda future: GLib.idle_add(finish, future))

    def load_addons(self, selected: int | None = None) -> None:
        profile = self.active_profile
        if profile is None:
            return

        if selected is None:
            selected = self.addon_selected

        def loaded(addons: list[Addon]) -> None:
            missing = [addon for addon in addons if stored_manifest(addon) is None]
            if not missing:
                self.render_addons(addons, selected=selected)
                return
            self.render_addons(addons, "Loading addon details…", loading=True)

            def hydrate() -> tuple[list[Addon], bool]:
                failed = False
                for addon in missing:
                    try:
                        manifest = self.addon_client.fetch_manifest(addon.url)
                    except AddonError:
                        failed = True
                    else:
                        profile.update_addon_manifest(addon, json.dumps(manifest))
                return profile.list_addons(), failed

            def hydrated(result: tuple[list[Addon], bool]) -> None:
                updated, failed = result
                self.render_addons(updated, "Some addon details could not be loaded." if failed else "",
                                   retry=self.load_addons if failed else None, selected=selected)

            self.run_addon_job(hydrate, hydrated, lambda error: self.render_addons(
                addons, error, retry=self.load_addons))

        self.render_addons([], "Loading addons…", loading=True)
        self.run_addon_job(profile.list_addons, loaded, lambda error: self.render_addons(
            [], error, retry=self.load_addons))

    def edit_addon_url(self, value: str = "", *, replace: Addon | None = None) -> None:
        anchor = self.page_focus() or self.addon_rows[0][-1]
        body, focus = addon_editor(lambda text: self.install_addon(text, replace), value)
        self.show_popover(anchor, body, focus, title="Edit addon" if replace else "Install addon",
                          message="Addon manifest URL")

    def install_addon(self, value: str, replace: Addon | None = None) -> None:
        self.close_popover()

        def change(profile: ProfileData) -> None:
            url = manifest_url(value)
            manifest = self.addon_client.fetch_manifest(url)
            existing = duplicate(profile.list_addons(), manifest, url)
            if existing is not None and (replace is None or existing.id != replace.id):
                raise AddonError(f"{manifest['name']} is already installed. Use Edit on it to "
                                 "change its link instead of adding it twice.")
            if replace is not None:
                profile.replace_addon(replace.url, url, json.dumps(manifest))
            else:
                profile.install_addon(url, json.dumps(manifest))

        self.change_addons(change, note="Saving addon…" if replace else "Installing addon…",
                           selected=replace.id if replace else None,
                           retry=lambda: self.edit_addon_url(value, replace=replace))

    def change_addons(self, change: Callable[[ProfileData], None], *,
                      selected: int | None = None, note: str = "Updating addons…",
                      retry: Callable[[], None] | None = None, action: str = "Edit",
                      quiet: bool = False) -> None:
        """Run an addon change off the main loop and re-render the page.

        ``quiet`` (move/enable/delete) keeps the list on screen instead of a loading state, and
        focus returns to the same button (``action``) of the ``selected`` addon.
        """
        profile = self.active_profile
        if profile is None:
            return

        def invalidate_home() -> bool:
            if not self.closed and self.active_profile is profile:
                self.home_dirty = True
                if self.discover is not None:
                    self.discover.loaded = False
                if self.section() == "Home":
                    self.prepare_home()
                    self.restore_focus()
            return GLib.SOURCE_REMOVE

        def job() -> list[Addon]:
            change(profile)
            GLib.idle_add(invalidate_home)
            return profile.list_addons()

        def failed(error: str) -> None:
            def show(addons: list[Addon]) -> None:
                self.render_addons(addons, error, retry=retry or (lambda: self.change_addons(
                    change, selected=selected, note=note)))

            self.run_addon_job(profile.list_addons, show, lambda _: show([]))

        if not quiet:
            self.render_addons([], note, loading=True)

        self.run_addon_job(job, lambda addons: self.render_addons(
            addons, selected=selected, action=action), failed)

    def open_profiles(self) -> None:
        self.refresh_profiles(self.profiles)
        self.nav.push_by_tag("Profiles")

    def refresh_profiles(self, profiles: list[Profile]) -> None:
        self.profiles = profiles
        active_id = self.active_profile.profile_id if self.active_profile is not None else None
        if not any(profile.id == active_id for profile in profiles):
            active_id = profiles[0].id
            self.active_profile = self.database.for_profile(active_id)
            self.home_dirty = True
            self.last_focus.clear()
        buttons = [self.button("Add profile", self.add_profile)]
        for profile in profiles:
            button = avatar(profile, active=profile.id == active_id)
            button.connect("clicked", self.profile_actions, profile)
            buttons.append(button)
        self.build_page("Profiles", buttons, grid=True)

    def show_popover(self, anchor: Gtk.Widget, content: Gtk.Widget, focus: Gtk.Widget, *,
                     title: str = "", message: str = "") -> None:
        """Open a centred TV dialog. Back or closing it returns focus to ``anchor``."""
        pop = TVDialog(content, title=title, message=message)
        self.close_popover()
        self.popover = pop
        pop.set_parent(self.dialog_host)
        pop.place()
        self.scrim.set_visible(True)

        def closed(widget: Gtk.Popover) -> None:
            if self.popover is widget:
                self.popover = None
                self.scrim.set_visible(False)
                if anchor.get_root() is self and anchor.get_mapped():
                    anchor.grab_focus()
                else:
                    self.restore_focus()
            widget.unparent()

        pop.connect("closed", closed)
        pop.popup()
        focus.grab_focus()

    def close_popover(self) -> None:
        pop = self.popover
        if pop is not None:
            pop.popdown()

    def profile_actions(self, anchor: Gtk.Button, profile: Profile) -> None:
        if self.busy:
            return

        def switch_to_profile() -> None:
            self.close_popover()
            self.switch_profile(profile)

        switch = dialog_button("Switch to " + profile.name, switch_to_profile, menu=True)
        items = [switch, dialog_button("Rename", lambda: self.edit_profile(
            anchor, profile.name, lambda name: self.database.rename_profile(profile.id, name)
        ), menu=True)]
        if len(self.profiles) > 1:
            items.append(dialog_button("Delete", lambda: self.confirm(
                anchor, f"Delete {profile.name}?", "Delete",
                lambda: self.change_profiles(lambda: self.database.delete_profile(profile.id)),
                detail="Their addons, progress, library and settings are removed."
            ), destructive=True, menu=True))
        self.show_popover(anchor, menu_list(items), switch, title=profile.name)

    def add_profile(self) -> None:
        self.edit_profile(self.cards["Profiles"][0], "", self.database.add_profile)

    def edit_profile(self, anchor: Gtk.Widget, name: str,
                     change: Callable[[str], object]) -> None:
        if self.busy:
            return
        self.close_popover()
        body, focus = name_editor(name, lambda value: self.change_profiles(lambda: change(value)))
        self.show_popover(anchor, body, focus, title="Rename profile" if name else "New profile")

    def change_profiles(self, change: Callable[[], object]) -> None:
        def job() -> list[Profile]:
            change()
            return self.database.list_profiles()

        def done(profiles: list[Profile]) -> None:
            self.close_popover()
            self.refresh_profiles(profiles)

        self.run_db(job, done)

    def confirm(self, anchor: Gtk.Widget, message: str, label: str,
                action: Callable[[], None], *, detail: str = "",
                destructive: bool = True) -> None:
        """Confirmation dialog: Cancel (focused first, safe on OK) and the action."""
        if self.busy:
            return
        self.close_popover()
        cancel = dialog_button("Cancel", self.close_popover)
        confirm = dialog_button(label, action, destructive=destructive)
        self.show_popover(anchor, action_row([cancel, confirm]), cancel, title=message,
                          message=detail)

    def backup(self, anchor: Gtk.Widget) -> None:
        self.confirm(anchor, "Back up all profiles?", "Back up", self.save_backup,
                     detail=f"Saved to {self.database.backup_path}", destructive=False)

    def save_backup(self) -> None:
        self.close_popover()
        self.run_db(self.database.backup, lambda _: self.toast.add_toast(Adw.Toast.new("Backup saved")))

    def confirm_restore(self, anchor: Gtk.Widget) -> None:
        self.confirm(anchor, "Restore from backup?", "Restore", self.restore_backup,
                     detail="This replaces all current profiles and their data with the backup.")

    def restore_backup(self) -> None:
        self.close_popover()
        self.run_db(self.database.restore, self.choose_initial_profile)

    def section(self) -> str:
        return self.nav.get_visible_page().get_tag()

    def remember_focus(self, *_args: object) -> None:
        focus = self.page_focus()
        page = self.nav.get_visible_page()
        self.rail.set_expanded(focus in self.rail.buttons.values() and self.rail.get_visible())
        if (focus is not None and page is not None and self.popover is None
                and focus.is_ancestor(page)):
            self.last_focus[self.section()] = focus
            reveal_focus(focus)
            if self.section() == "Settings":
                category = self.settings_hub.category_of(focus)
                if category is not None:
                    self.settings_hub.show(category)
                self.settings_hub.remember(focus)
            if self.section() == "Home" and self.home is not None:
                self.home.follow_focus(focus)
                if isinstance(focus, PosterCard):
                    self.home.preview(focus.meta)

    def restore_focus(self) -> None:
        name = self.section()
        rows = self.focus_rows(name)
        previous = self.last_focus.get(name)
        if name == "Playback" and self.playback is not None:
            self.playback.grab_focus()
        elif any(previous in row for row in rows):
            previous.grab_focus()
        elif rows:
            rows[0][0].grab_focus()
        elif self.rail.get_visible():
            self.rail_button(name).grab_focus()

    def on_page(self, *_args: object) -> None:
        self.reset_exit()
        section = self.section()
        page = self.nav.get_visible_page()
        if page is not None and page.get_child() is not None and section != "Playback":
            restart_animation(page.get_child(), "page-enter")
        if section != "Trakt":
            self.trakt.cancel_sign_in()
        if section != "Playback" and self.playback is not None:
            self.stop_playback()
        self.stage_frame.set_visible(section == "Home" and bool(self.stage_url)
                                     and self.stage_stack.get_visible_child() is not None)
        size = layout.current
        # Root pages leave room for the rail; nested pages use a smaller margin; video is edge
        # to edge.
        self.nav.set_margin_start(0 if section == "Playback" or section in PANEL_PAGES else
                                  size.px(size.content_start) - size.px(size.focus_pad)
                                  if section in DESTINATIONS else size.px(64))
        show_rail = (self.active_profile is not None and section in DESTINATIONS
                     and section not in PANEL_PAGES)
        self.rail.set_visible(show_rail)
        self.rail.set_active(section)
        if not show_rail:
            self.rail.set_expanded(False)
        if section not in ("Streams", "Playback"):
            if self.auto_pick is not None:
                self.auto_pick.cancel()
                self.auto_pick = None
            self.pending_playback = None
            self.streams = None
            self.last_focus.pop("Streams", None)
        if section not in ("Details", "Streams", "Playback"):
            self.details = None
            self.last_focus.pop("Details", None)
        if section == "Home":
            self.prepare_home()
        if section == "Library" and self.library is not None:
            self.library.load()
        if section == "Discover" and self.discover is not None:
            self.discover.load()
        if section == "Settings":
            self.load_settings_values()
        if section not in ("Home", "Discover", "Search", "Library", "Details", "Streams"):
            self.set_tint(None)
        self.restore_focus()

    def open_section(self, name: str) -> None:
        self.reset_exit()
        if self.active_profile is None or self.busy:
            return
        if (name in ("Settings", "Addons") and self.profile_lock.settings_locked
                and not self.settings_unlocked):
            def unlocked() -> None:
                self.settings_unlocked = True
                self.open_section(name)

            self.ask_pin(self.page_focus() or self.rail_button("Home"), "Settings are locked",
                         self.profile_lock.pin, unlocked)
            return
        if self.playback is not None:
            self.stop_playback()
        if name == self.section():
            if name == "Home":
                self.scroll_home_to_top()
            return
        if name == "Addons":
            self.render_addons([], "Loading addons…", loading=True)
        if self.section() != "Home":
            self.nav.pop_to_tag("Home")
        if name != "Home":
            self.nav.push_by_tag(name)
            if name == "Addons":
                self.load_addons()
        self.restore_focus()

    def scroll_home_to_top(self) -> None:
        if self.home is None:
            return
        rows = self.home.focus_rows()
        if rows:
            rows[0][0].grab_focus()
        adjustment = self.home.scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_lower())

    def reset_exit(self) -> None:
        self.policy.reset()
        if self.exit_toast is not None:
            self.exit_toast.dismiss()
            self.exit_toast = None

    def context_menu(self, card: PosterCard) -> None:
        profile = self.active_profile
        home = self.home
        origin = self.section()
        if profile is None or home is None or origin not in ("Home", "Search", "Library"):
            return
        type_, item_id = card.meta["type"], card.meta["id"]

        def current() -> bool:
            return (self.home is home and self.section() == origin
                    and self.get_focus() is card)

        def status() -> tuple[bool, Progress | None]:
            saved = any((item.type, item.meta_id) == (type_, item_id)
                        for item in profile.list_library())
            item = next((item for item in list_progress(profile)
                         if (item.type, item.meta_id) == (type_, item_id)
                         and not item.watched and item.position_s > 0), None)
            return saved, item

        def show(result: tuple[bool, Progress | None]) -> None:
            saved, item = result

            def toggle() -> None:
                self.close_popover()
                self.set_library(card.meta, not saved, lambda added: self.notify(
                    "Added to Library" if added else "Removed from Library"), self.notify)

            def mark() -> None:
                self.close_popover()
                video_id = item.video_id if item is not None else ""
                position = item.position_s if item is not None else 0
                duration = item.duration_s if item is not None else 0
                progress = Progress(type_, item_id, video_id, max(position, duration),
                                    duration, True, datetime.now(timezone.utc).isoformat())

                def push() -> bool:
                    if not self.closed:
                        self.trakt.mark(profile, progress)
                    return GLib.SOURCE_REMOVE

                def change() -> tuple[list[Addon], list[Progress]]:
                    profile.put_progress(progress)
                    GLib.idle_add(push)
                    return profile.list_addons(), list_progress(profile)

                def done(result: tuple[list[Addon], list[Progress]]) -> None:
                    home.update_continue(*result)
                    self.notify("Marked watched")

                self.submit_browse(profile, lambda: self.home is home, change, done, self.notify)

            first = dialog_button("Remove from Library" if saved else "Add to Library", toggle,
                                  menu=True)
            items = [first]
            # A series poster can mark the episode currently being resumed.
            if type_ != "series" or item is not None:
                items.append(dialog_button("Mark watched", mark, menu=True))
            if item is not None and getattr(card, "progress", None) is not None:
                def forget() -> None:
                    self.close_popover()
                    cleared = replace(item, position_s=0,
                                      updated_at=datetime.now(timezone.utc).isoformat())

                    def change() -> tuple[list[Addon], list[Progress]]:
                        profile.put_progress(cleared)
                        return profile.list_addons(), list_progress(profile)

                    def done(result: tuple[list[Addon], list[Progress]]) -> None:
                        home.update_continue(*result)
                        self.notify("Removed from Continue Watching")

                    self.submit_browse(profile, lambda: self.home is home, change, done,
                                       self.notify)

                items.append(dialog_button("Remove from Continue Watching", forget, menu=True))
            self.show_popover(card, menu_list(items), first, title=title(card.meta))

        self.submit_browse(profile, current, status, show, self.notify)

    def move_settings_focus(self, focus: Gtk.Widget | None, direction: str) -> bool:
        """Categories on the left, the current category's rows on the right."""
        hub = self.settings_hub
        categories = [button for button in hub.categories if button.get_visible()]
        category = hub.category_of(focus)
        pane = hub.pane_of(focus)
        if category is not None:
            if direction in ("up", "down"):
                categories[next_index(categories.index(focus), direction, len(categories))
                           ].grab_focus()
            elif direction == "right":
                row = hub.entry_row(category)
                if row is not None:
                    row.grab_focus()
        elif pane is not None:
            rows = hub.rows[pane]
            if direction in ("up", "down"):
                rows[next_index(rows.index(focus), direction, len(rows))].grab_focus()
            elif direction == "left":
                hub.category_buttons[pane].grab_focus()
        else:
            self.restore_focus()
        return True

    def rail_button(self, section: str) -> Gtk.Button:
        """The rail entry for a page; pages without one (Addons, hidden Discover) use Home."""
        button = self.rail.buttons.get(section)
        if button is None or not button.get_visible():
            button = self.rail.buttons["Home" if section != "Addons" else "Settings"]
        return button

    def move_browse_focus(self, section: str, focus: Gtk.Widget | None, direction: str) -> bool:
        """D-pad between rows of cards. Every row remembers its last focused card."""
        rail_button = self.rail_button(section) if self.rail.get_visible() else None
        rows = self.focus_rows(section)
        for row_index, row in enumerate(rows):
            try:
                index = row.index(focus)
            except ValueError:
                continue
            if direction == "left" and index == 0:
                if rail_button is not None:
                    rail_button.grab_focus()
            elif direction in ("left", "right"):
                target = row[next_index(index, direction, len(row))]
                self.row_memory[id(row)] = target
                target.grab_focus()
            else:
                self.row_memory[id(row)] = focus
                target_row = rows[next_index(row_index, direction, len(rows))]
                remembered = self.row_memory.get(id(target_row))
                if remembered in target_row:
                    remembered.grab_focus()
                else:
                    target_row[min(index, len(target_row) - 1)].grab_focus()
            return True
        self.restore_focus()
        return True

    def show_dialog(self, dialog: Gtk.Window) -> None:
        self.dialog = dialog
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        self.remote.attach_back_controller(dialog)
        dialog.connect("close-request", self.dialog_closed)
        dialog.present()

    def dialog_closed(self, *_args: object) -> bool:
        self.dialog = None
        self.restore_focus()
        return False

    def handle_back(self) -> None:
        if self.section() == "Settings" and self.popover is None and self.dialog is None:
            pane = self.settings_hub.pane_of(self.page_focus())
            if pane is not None:
                self.reset_exit()
                self.settings_hub.category_buttons[pane].grab_focus()
                return
        if (self.playback is not None and self.popover is None and self.dialog is None
                and self.playback.hide_hud()):
            self.reset_exit()
            return
        pop = self.popover
        section = self.section()
        adjustment = self.home.scroll.get_vadjustment() if section == "Home" and self.home else None
        result = self.policy.decide(time.monotonic(), overlay=pop is not None or self.dialog is not None,
                                    playing=self.player_stop is not None,
                                    depth=self.nav.get_navigation_stack().get_n_items(),
                                    root=section in DESTINATIONS and section != "Home",
                                    scrolled_home=adjustment is not None
                                    and adjustment.get_value() > adjustment.get_lower())
        if self.busy and result in (Back.HOME, Back.POP):
            return
        if result == Back.CLOSE_OVERLAY:
            if pop is not None:
                pop.popdown()
            elif self.dialog is not None:
                self.dialog.close()
        elif result == Back.STOP_PLAYER:
            stop, self.player_stop = self.player_stop, None
            if stop is not None:
                stop()
            self.restore_focus()
        elif result == Back.HOME:
            # Addons is opened from Settings, so Back returns there.
            self.open_section("Settings" if section == "Addons" else "Home")
        elif result == Back.TOP:
            self.reset_exit()
            self.scroll_home_to_top()
        elif result == Back.POP:
            self.nav.pop()
        elif result == Back.EXIT:
            self.close()
        else:
            if self.exit_toast is not None:
                self.exit_toast.dismiss()
            self.exit_toast = Adw.Toast.new("Press Back again to exit")
            self.exit_toast.set_timeout(2)
            self.toast.add_toast(self.exit_toast)

    def check_idle(self) -> bool:
        if self.closed:
            return GLib.SOURCE_REMOVE
        if (not self.ambient.active and self.popover is None and ambient_due(
                self.ambient_prefs, time.monotonic() - self.last_input,
                self.playback is not None)):
            artwork = [self.stage_url] if self.stage_url else []
            if self.home is not None:
                artwork += [str(card.meta.get("background") or "") for row in self.home.rows
                            for card in row.buttons if isinstance(card, PosterCard)]
            self.ambient.start(self.ambient_prefs, artwork)
        return GLib.SOURCE_CONTINUE

    def handle_action(self, action: Action, digit: int | None = None) -> bool:
        self.last_input = time.monotonic()
        if self.ambient.active:
            self.ambient.stop()  # the press only wakes the screen; focus is where it was
            return True
        if action == Action.BACK:
            self.handle_back()
            return True
        self.reset_exit()
        if self.auto_pick is not None and self.section() == "Streams":
            self.auto_pick.cancel()  # any button: the viewer chooses
        if self.busy:
            return True
        root = self.dialog or self
        focus = self.page_focus() if root is self else root.get_focus()
        pop = self.popover
        if self.playback is not None and pop is None and self.dialog is None:
            if action == Action.OK_LONG:
                view = self.playback
                self.remote.after_ok_release(lambda: view.handle_action(action, focus)
                                             if self.playback is view else None)
                return True
            return self.playback.handle_action(action, focus)
        if action in DIRECTIONS:
            direction = DIRECTIONS[action]
            if pop is not None or self.dialog is not None:
                (pop or root).child_focus(GTK_DIRECTIONS[direction])
                return True
            section = self.section()
            rail = self.rail.visible_buttons()
            if focus in rail:
                if direction == "right":
                    self.restore_focus()
                elif direction in ("up", "down"):
                    rail[next_index(rail.index(focus), direction, len(rail))].grab_focus()
                return True
            if section == "Settings":
                return self.move_settings_focus(focus, direction)
            if section in ("Home", "Details", "Search", "Library", "Discover", "Streams", "Addons"):
                return self.move_browse_focus(section, focus, direction)
            cards = self.cards.get(section, [])
            if not cards:
                return True
            index = cards.index(focus) if focus in cards else 0
            if section in ("Profiles", "Choose a profile", "Loading"):
                target = grid_index(index, direction, len(cards))
            elif direction == "left" and section in ("Settings", "Addons"):
                self.rail_button(section).grab_focus()
                return True
            elif section in ("Addons", "Home rows", "Subtitles"):
                target = next_index(index, direction, len(cards)) if direction in ("up", "down") else index
            else:
                target = next_index(index, direction, len(cards)) if direction in ("left", "right") else index
            cards[target].grab_focus()
            return True
        if action == Action.OK_SHORT:
            if isinstance(focus, Gtk.Button):
                focus.emit("clicked")
            return True
        if action == Action.OK_LONG:
            if (self.section() in ("Home", "Search", "Library")
                    and isinstance(focus, PosterCard) and pop is None):
                self.remote.after_ok_release(lambda: self.context_menu(focus))
            return True
        return False

    def on_close(self, *_args: object) -> bool:
        self.closed = True
        if self.search is not None:
            self.search.cancel()
        self.stop_playback()
        self.trakt.close()
        self.worker.shutdown(wait=False)
        if self.addon_job is not None:
            self.addon_job.cancel()
        self.images.close()
        self.skip_provider.close()
        self.tmdb.close()
        if self.phone is not None:
            self.phone.stop()
        if self.local is not None:
            self.local.close()
        self.subtitle_cache.close()
        self.browse_worker.shutdown(wait=False, cancel_futures=True)

        def close_clients() -> None:
            self.browse_worker.shutdown(wait=True)
            self.addon_client.close()
            self.images.finish_close()

        self.addon_worker.submit(close_clients)
        self.addon_worker.shutdown(wait=False)
        self.remote.close()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self.css)
        return False
