"""Fullscreen remote-first application shell."""
from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .addons import (  # noqa: E402
    TIMEOUT, TIMEOUT_SETTING, TIMEOUTS, AddonClient, AddonError, Json, find_meta,
)
from .db import Addon, Database, Profile, ProfileData, Progress  # noqa: E402
from .images import ImageLoader  # noqa: E402
from .navigation import BackPolicy  # noqa: E402
from .remote_input import RemoteInput  # noqa: E402
from . import deep_links, layout  # noqa: E402
from .theme import AVATAR_COLORS, Appearance, themed_css, tinted_background  # noqa: E402
from .profile_avatars import read_builtins  # noqa: E402
from .fanart import FanartClient  # noqa: E402
from .mdblist import (  # noqa: E402
    MDBListClient, RatingsError, RatingsPrefs, SETTING as RATINGS_SETTING, rating_line,
)
from .trakt import (  # noqa: E402
    CREDENTIALS as TRAKT_CREDENTIALS, TraktCredentials, TraktError, cached_snapshot,
    list_progress, merge_progress,
)

from .views.common import PosterCard, ScrollBody, picture, title  # noqa: E402
from .views.details import DetailsView  # noqa: E402
from .views.person import PersonView  # noqa: E402
from .views.discover import DiscoverView  # noqa: E402
from .views.home import HomeView  # noqa: E402
from .views.library import LibraryView  # noqa: E402
from .views.rail import DESTINATIONS, SideRail  # noqa: E402
from .views.search import SearchView  # noqa: E402
from .views.profiles import avatar, profile_grid  # noqa: E402
from .views.text_input import TextForm, text_editor  # noqa: E402

from .views.playback import PlaybackView  # noqa: E402
from .views.streams import StreamsView  # noqa: E402
from .views.settings_hub import SettingsHub  # noqa: E402
from .views.tv import (  # noqa: E402
    ModalPanel, TVDialog, TextDialog, action_row, dialog_button, menu_list,
)
from .views.auto_pick import AutoPick  # noqa: E402
from .library_logic import bulk_marks  # noqa: E402
from .external_subtitles import SubtitleCache  # noqa: E402
from . import updates  # noqa: E402
from .ambient_prefs import (  # noqa: E402
    SETTING as AMBIENT_SETTING, AmbientPrefs, due as ambient_due,
)
from .views.ambient import AmbientScreen  # noqa: E402
from . import parental  # noqa: E402
from .phone_setup import PhoneSetup  # noqa: E402
from . import local_source  # noqa: E402
from .metadata import (  # noqa: E402
    ART_FIELDS, SETTING as METADATA_SETTING, MetadataError, MetadataPrefs, TmdbClient, merge_providers,
)
from .skip_segments import SkipProvider  # noqa: E402
from .display import FrameRateMatcher  # noqa: E402
from .views.trakt import TraktSettings  # noqa: E402
from .music_proxy import MusicProxy  # noqa: E402
from .subsonic import MusicServer, SETTING as MUSIC_SETTING  # noqa: E402
from .music_actions import HISTORY as MUSIC_HISTORY  # noqa: E402
from .controllers.music_actions import MusicActionsController  # noqa: E402
from .music_queue import SETTING as MUSIC_QUEUE  # noqa: E402
from .controllers.music_playback import QUALITY as MUSIC_QUALITY, MusicPlaybackController  # noqa: E402
from .controllers.music import MusicController  # noqa: E402
from .controllers.library import LibraryController  # noqa: E402
from .controllers.navigation import PANEL_PAGES, NavigationController  # noqa: E402
from .controllers.playback import PlaybackController  # noqa: E402
from .controllers.settings import SettingsController  # noqa: E402
from .controllers.avatars import AvatarController  # noqa: E402
from .controllers.browse import BrowseController  # noqa: E402
from .controllers.collections import CollectionsController  # noqa: E402
from .controllers.addons import AddonsController  # noqa: E402
from .controllers.simkl import SimklController  # noqa: E402
from .simkl import SimklClient  # noqa: E402

Result = TypeVar("Result")


log = logging.getLogger(__name__)


class CinemaWindow(MusicActionsController, MusicPlaybackController, MusicController, SettingsController, AddonsController, SimklController, CollectionsController,
                   BrowseController, AvatarController, LibraryController, NavigationController,
                   PlaybackController, Adw.ApplicationWindow):
    def __init__(self, application: Adw.Application, *, enable_cec: bool = True,
                 database: Database | None = None) -> None:
        super().__init__(application=application, title="xFlowLab")
        self.set_default_size(1280, 720)
        self.fullscreen()
        self.database = database if database is not None else Database()
        self.avatar_assets: dict[str, bytes] = {}
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.addon_client = AddonClient()
        self.trakt = TraktSettings(self)
        self.images = ImageLoader()
        self.skip_provider = SkipProvider(self.images.directory.parent)
        self.subtitle_cache = SubtitleCache(self.images.directory.parent / "subtitles")
        self.mdblist = MDBListClient()
        self.mdblist_prefs = RatingsPrefs()
        self.fanart = FanartClient()
        self.tmdb = TmdbClient(self.images.directory.parent / "tmdb")
        # Local files are served as a built-in addon on 127.0.0.1.
        self.local_config = local_source.Config()
        self.music_proxy = MusicProxy()
        self.init_music_playback()
        self.music_home = None
        self.music_page_number = 0
        self.apply_music_config(MusicServer(), None)
        self.local: local_source.LocalSource | None = None
        self.simkl = SimklClient()
        self.simkl_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="simkl")
        self.simkl_syncing: set[ProfileData] = set()
        self.simkl_timer = 0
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
        self.person: PersonView | None = None
        self.streams: StreamsView | None = None
        self.playback: PlaybackView | None = None
        self.pending_playback: object | None = None
        self.addon_worker = ThreadPoolExecutor(max_workers=1)
        self.addon_job: Future | None = None
        self.closed = False
        self.profiles: list[Profile] = []
        self.active_profile: ProfileData | None = None
        self.pending_title_link: deep_links.TitleLink | None = None
        self.title_link_dialog: ModalPanel | None = None
        self.title_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="title-link")
        self.title_job: Future[Json] | None = None
        self.title_cancel: Event | None = None
        self.details_jobs: list[Future] = []
        self.policy = BackPolicy()
        self.player_stop: Callable[[], None] | None = None
        self.dialog: Gtk.Window | None = None
        self.popover: TVDialog | ModalPanel | None = None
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
        self.music_bar = self.build_music_bar()
        root.add_overlay(self.music_bar)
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
        self.stage, self.content_layer = stage, root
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
        self.display_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="display")
        self.afr_requested = False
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
        self.update_music_rail()
        self.rail.set_active(self.section())
        layout.animations = not appearance.reduce_motion
        self.settings_hub.stack.set_transition_type(
            Gtk.StackTransitionType.NONE if appearance.reduce_motion
            else Gtk.StackTransitionType.CROSSFADE)
        self.stage_stack.set_transition_duration(0 if appearance.reduce_motion else 220)
        if self.active_profile is not None and self.section() == "Settings":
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
            self.open_pending_title()
            return GLib.SOURCE_REMOVE

        self.worker.submit(job).add_done_callback(lambda future: GLib.idle_add(finish, future))

    def load_profiles(self) -> None:
        def load() -> tuple[list[Profile], dict[str, bytes], dict]:
            profiles = self.database.initialize()
            if self.local is None:
                try:
                    secret = local_source.identity(
                        self.database.path.with_name("local-addon.json"))
                    self.music_proxy.use_install_secret(secret)
                    self.local = local_source.LocalSource(lambda: self.local_config, secret,
                                                          self.music_proxy)
                except OSError:
                    log.warning("Local media addon unavailable", exc_info=True)
            return profiles, read_builtins(), self.read_startup()

        def ready(result: tuple[list[Profile], dict[str, bytes], dict]) -> None:
            profiles, self.avatar_assets, startup = result
            self.choose_initial_profile(profiles, startup)

        self.run_db(load, ready)

    def startup_file(self) -> Path:
        return self.database.path.with_name("startup.json")

    def read_startup(self) -> dict:
        try:
            startup = json.loads(self.startup_file().read_text())
        except (OSError, ValueError):
            return {}
        return startup if isinstance(startup, dict) else {}

    def choose_initial_profile(self, profiles: list[Profile], startup: dict) -> None:
        self.profiles = profiles
        self.stop_music()
        self.active_profile = None
        self.local_config = local_source.Config()
        self.apply_music_config(MusicServer(), None)
        self.stop_phone_setup()
        self.trakt.start(None)
        self.simkl_start(None)
        self.settings_unlocked = False
        self.last_focus.clear()
        if self.search is not None:
            self.search.cancel()
        if self.home is not None:
            self.home.hero.cancel_requests()
        self.apply_appearance(Appearance())
        buttons = [avatar(profile, assets=self.avatar_assets) for profile in profiles]
        for button, profile in zip(buttons, profiles):
            button.connect("clicked", lambda _, profile=profile: self.switch_profile(profile))
        self.build_page("Choose a profile", buttons, grid=True)
        self.nav.replace([self.pages["Choose a profile"]])
        last = next((profile for profile in profiles
                     if startup.get("mode") == "Last"
                     and profile.id == startup.get("last")), None)
        if len(profiles) == 1 or last is not None:
            self.switch_profile(last or profiles[0])

    def switch_profile(self, profile: Profile) -> None:
        """Read profile settings off the UI thread before offering the PIN if required."""
        data = self.database.for_profile(profile.id)
        keys = (parental.SETTING, local_source.SETTING, "appearance", "stream_chip",
                TIMEOUT_SETTING, AMBIENT_SETTING, METADATA_SETTING, RATINGS_SETTING, TRAKT_CREDENTIALS,
                MUSIC_SETTING, MUSIC_QUEUE, MUSIC_QUALITY, MUSIC_HISTORY)

        def ready(values: dict[str, object]) -> None:
            lock = parental.Lock.load(values.get(parental.SETTING))

            def activate() -> None:
                self.activate_profile(profile, data, lock, values)

            if lock.pin:
                anchor = self.page_focus() or self.rail_button("Home")
                self.ask_pin(anchor, f"{profile.name}'s PIN", lock.pin, activate)
            else:
                activate()

        self.run_db(lambda: data.get_settings(keys), ready)

    def ask_pin(self, anchor: Gtk.Widget, heading: str, stored: str,
                unlocked: Callable[[], None]) -> None:
        """PIN entry dialog; the check runs off the main loop (scrypt is deliberately slow)."""
        pending = False

        def entered(pin: str) -> None:
            nonlocal pending
            prompt = self.popover
            if pending or prompt is None:
                return
            pending = True

            def verdict(future: Future) -> bool:
                if self.closed or self.popover is not prompt:
                    return GLib.SOURCE_REMOVE
                if not future.cancelled() and future.exception() is None and future.result():
                    self.close_popover()
                    unlocked()
                else:
                    self.close_popover()
                    self.notify("Wrong PIN.")
                return GLib.SOURCE_REMOVE

            self.browse_worker.submit(parental.check_pin, pin, stored).add_done_callback(
                lambda future: GLib.idle_add(verdict, future))

        body, focus = text_editor("", entered, placeholder="PIN", max_length=8,
                                      numeric=True, masked=True, submit="OK")
        self.show_popover(anchor, body, focus, title=heading)

    def activate_profile(self, profile: Profile, data: ProfileData, lock: parental.Lock,
                         values: dict[str, object]) -> None:
        self.stop_music()
        self.local_config = local_source.Config.load(values.get(local_source.SETTING))
        self.stop_phone_setup()
        if self.local_config.active:
            self.worker.submit(self.sync_local_addon, data, self.local_config)
        self.profile_lock = lock
        parental.set_current(lock)
        self.settings_unlocked = False
        self.worker.submit(self.remember_last_profile, profile.id)
        if self.search is not None:
            self.search.cancel()
        self.active_profile = active = data
        self.apply_music_config(MusicServer.load(values.get(MUSIC_SETTING)), None)
        self.load_music_queue(values.get(MUSIC_QUEUE), values.get(MUSIC_QUALITY))
        self.music_history = values.get(MUSIC_HISTORY) is True
        self.trakt.set_credentials(data, TraktCredentials.load(values.get(TRAKT_CREDENTIALS)))
        self.settings_values = {}
        self.settings_hub.reset_panes()
        self.mdblist_prefs = RatingsPrefs.load(values.get(RATINGS_SETTING))
        self.metadata_prefs = MetadataPrefs.load(values.get(METADATA_SETTING))
        self.ambient_prefs = AmbientPrefs.load(values.get(AMBIENT_SETTING))
        self.apply_appearance(Appearance.load(values.get("appearance")))
        chip, timeout = values.get("stream_chip"), values.get(TIMEOUT_SETTING)
        self.stream_chip = chip if isinstance(chip, str) and chip else "All"
        self.addon_client.timeout = timeout if timeout in TIMEOUTS else TIMEOUT

        self.submit_browse(active, lambda: True,
                           lambda: updates.due(active.get_setting(updates.SETTING), time.time()),
                           lambda due: self.check_updates() if due else None, lambda _: None)
        self.home_dirty = True
        self.last_focus.clear()
        self.prepare_home()
        self.prepare_collection_pages(self.active_profile)
        self.trakt.start(self.active_profile)
        self.simkl_start(self.active_profile)
        self.nav.replace([self.pages["Home"]])
        self.restore_focus()
        self.open_pending_title()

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
            return
        if name == "Discover":
            self.build_page(name, [self.button("Home", lambda: self.open_section("Home"))])
        else:
            self.build_page(name, [])

    def notify(self, message: str) -> None:
        self.toast.add_toast(Adw.Toast.new(message))

    def submit_browse(self, profile: ProfileData, current: Callable[[], bool],
                      job: Callable[[], Result], done: Callable[[Result], None],
                      failed: Callable[[str], None]) -> Future[Result]:
        def finish(future: Future[Result]) -> bool:
            if self.closed or self.active_profile is not profile or not current():
                return GLib.SOURCE_REMOVE
            try:
                result = future.result()
            except CancelledError:
                return GLib.SOURCE_REMOVE
            except (AddonError, MetadataError, RatingsError, TraktError) as error:
                failed(str(error))
            except Exception:
                log.exception("Browsing operation failed")
                failed("Could not load or save this item.")
            else:
                done(result)
            return GLib.SOURCE_REMOVE

        future = self.browse_worker.submit(job)
        future.add_done_callback(lambda result: GLib.idle_add(finish, result))
        return future

    def prepare_home(self) -> None:
        profile = self.active_profile
        if profile is None or not self.home_dirty:
            return
        self.home_dirty = False
        self.last_focus.pop("Home", None)
        if self.home is not None:
            self.home.hero.cancel_requests()

        def submit(job: Callable, done: Callable, failed: Callable) -> None:
            self.submit_browse(profile, lambda: self.home is view, job, done, failed)

        def fetch_ratings(meta: Json, done: Callable[[str], None]) -> Future[str] | None:
            prefs = self.mdblist_prefs
            if prefs.hero:
                return self.load_ratings(profile, prefs, meta, lambda: self.home is view,
                                         done, lambda _: None)
            return None

        def fetch_artwork(meta: Json, done: Callable[[Json], None]) -> Future[Json] | None:
            prefs = self.metadata_prefs
            if self.active_profile is not profile or not (prefs.fanart_key or prefs.tmdb_key):
                return
            if prefs.preferred_artwork == "Addon first" and all(meta.get(field) for field in ART_FIELDS):
                return
            if not re.fullmatch(r"tt[0-9]+", str(meta.get("imdb_id") or meta.get("id", ""))):
                return
            return self.submit_browse(profile, lambda: self.home is view and prefs == self.metadata_prefs,
                               lambda: self.enrich_metadata(profile, prefs, meta), done,
                               lambda _: None)

        client = self.trakt.client
        view = HomeView(profile, self.addon_client, self.images, submit, self.open_details,
                        lambda: self.content_ready("Home"),
                        trakt_configured=client.configured,
                        show_art=self.set_stage_art, see_all=self.see_all,
                        discover=lambda key: client.discover(profile, key),
                        trakt_client=client if client.configured else None,
                        fetch_ratings=fetch_ratings, fetch_artwork=fetch_artwork,
                        open_collection=self.show_collection)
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

        def save_browse(job: Callable, done: Callable, failed: Callable) -> None:
            def finish(future: Future) -> bool:
                if self.closed or self.active_profile is not profile:
                    return GLib.SOURCE_REMOVE
                try:
                    done(future.result())
                except Exception:
                    log.exception("Could not save browse settings")
                    self.notify("Could not save browse settings.")
                return GLib.SOURCE_REMOVE

            self.worker.submit(job).add_done_callback(lambda future: GLib.idle_add(finish, future))

        search = SearchView(profile, self.addon_client, self.images, submit_search,
                            self.open_details, lambda: self.content_ready("Search"),
                            self.edit_browse_filters, self.confirm_search_history_clear, save=save_browse)
        library = LibraryView(profile, self.images, submit_library, self.open_details,
                              lambda: self.content_ready("Library"), self.choose_library_list,
                              self.manage_library_collection,
                              lambda: self.refresh_collection_views(library=False))
        discover = DiscoverView(profile, self.addon_client, self.images, submit_discover,
                                self.open_details, lambda: self.content_ready("Discover"),
                                self.edit_browse_filters, save=save_browse)
        self.search, self.library, self.discover = search, library, discover
        search.load_settings()
        self.pages["Search"].set_child(search)
        self.pages["Library"].set_child(library)
        self.pages["Discover"].set_child(discover)

    def open_title_uris(self, uris: Iterable[str]) -> None:
        # This window shows one title at a time.
        invalid = False
        for uri in uris:
            if (link := deep_links.parse(uri)) is not None:
                self.pending_title_link = link
            else:
                invalid = True
        if (self.pending_title_link is not None and self.title_link_dialog is not None
                and self.popover is self.title_link_dialog):
            self.close_popover()
        if invalid:
            self.notify("Invalid xFlowLab title link.")
        self.open_pending_title()

    def open_pending_title(self) -> None:
        # Submit only when the previous lookup has drained. Incoming links overwrite
        # the pending slot while a blocking provider request winds down.
        profile, link = self.active_profile, self.pending_title_link
        if (profile is None or link is None or self.closed or self.busy
                or self.popover is not None or self.dialog is not None
                or self.title_job is not None):
            return
        self.pending_title_link = None
        self.ambient.stop()
        self.last_input = time.monotonic()
        prefs = self.metadata_prefs
        origin = self.nav.get_visible_page()
        anchor = self.page_focus() or self.rail_button("Home")
        status = Gtk.Label(label="Loading title…", wrap=True)
        cancel = dialog_button("Cancel", self.close_popover)
        retry = Gtk.Button(label="Retry", css_classes=["dialog-button"], visible=False)
        retry_handler = retry.connect("clicked", lambda _: load(refresh=True))
        panel = ModalPanel(status, action_row([cancel, retry]), title="Open title", message="")
        panel.connect("closed", lambda _: retry.disconnect(retry_handler))
        self.title_link_dialog = panel
        self.show_popover(anchor, panel, cancel)

        def current() -> bool:
            return (self.pending_title_link is None and self.popover is panel and not self.closed
                    and self.active_profile is profile and self.nav.get_visible_page() is origin)

        def failed(message: str) -> None:
            status.set_label(message)
            retry.set_visible(True)
            retry.grab_focus()

        def ready(meta: Json) -> None:
            if not meta:
                failed("No addon returned details for this title.")
            elif not parental.visible(meta):
                self.close_popover()
                self.notify("This title is restricted by this profile.")
            else:
                self.close_popover()
                self.show_details(meta, resolved=meta)

        def load(*, refresh: bool = False) -> None:
            if self.title_job is not None or not current():
                return
            status.set_label("Loading title…")
            cancel.grab_focus()
            retry.set_visible(False)
            cancelled = self.title_cancel = Event()
            self.title_job = self.title_worker.submit(
                lambda: deep_links.resolve(link, profile.list_addons(), self.addon_client,
                                           self.tmdb, prefs, refresh=refresh, cancelled=cancelled))
            self.title_job.add_done_callback(lambda future: GLib.idle_add(finished, future))

        def finished(future: Future[Json]) -> bool:
            self.title_job = None
            self.title_cancel = None
            try:
                if current():
                    try:
                        meta = future.result()
                    except (AddonError, MetadataError) as error:
                        failed(str(error))
                    except Exception:
                        log.exception("Title link lookup failed")
                        failed("Could not load this title.")
                    else:
                        ready(meta)
                elif self.title_link_dialog is panel:
                    self.close_popover()
            finally:
                self.open_pending_title()
            return GLib.SOURCE_REMOVE

        load()

    def clear_details_jobs(self) -> None:
        for future in self.details_jobs:
            future.cancel()
        self.details_jobs.clear()

    def track_details_job(self, future: Future | None) -> None:
        self.details_jobs = [job for job in self.details_jobs if not job.done()]
        if future is not None:
            self.details_jobs.append(future)

    def open_details(self, card: PosterCard) -> None:
        self.last_focus[self.section()] = card
        self.show_details(card.meta)

    def show_details(self, meta: Json, *, resolved: Json | None = None) -> None:
        profile = self.active_profile
        if profile is None:
            return
        type_, item_id = meta["type"], meta["id"]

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
                self.simkl_mark(profile, progress)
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
                        self.simkl_mark(profile, mark)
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

        view = DetailsView(meta, self.images, self.request_playback, toggle,
                           lambda: self.content_ready("Details"),
                           mark_watched if type_ == "movie" else None,
                           series_marks if type_ == "series" else None,
                           lambda yt_id: self.play_trailer(yt_id, title(view.meta)))
        view.trakt_watchlist.connect("clicked", lambda button:
                                     self.trakt.watchlist_menu(profile, button, view.meta))
        self.clear_details_jobs()
        self.last_focus.pop("Details", None)
        self.details = view
        page = Adw.NavigationPage.new(view, "Details")
        page.set_tag("Details")
        self.push_page(page, replacing=("Details", "Person", "Streams", "Playback"))

        def current() -> bool:
            return self.details is view

        def load(*, refresh: bool = False) -> None:
            view.loading()

            def retry() -> None:
                load(refresh=True)

            def local() -> tuple[list[Addon], list[Progress], bool, bool]:
                progress = [item for item in list_progress(profile)
                            if (item.type, item.meta_id) == (type_, item_id)]
                saved = any((item.type, item.meta_id) == (type_, item_id)
                            for item in profile.list_library())
                return profile.list_addons(), progress, saved, profile.get_trakt_auth() is not None

            def local_ready(result: tuple[list[Addon], list[Progress], bool, bool]) -> None:
                addons, progress, saved, authorized = result
                view.trakt_watchlist.set_visible(authorized and self.trakt.client.configured
                                                and bool(re.fullmatch(r"tt[0-9]+", item_id)))

                def unavailable(error: str) -> None:
                    view.loaded({}, progress, saved)
                    view.offer_retry(error, retry)

                def metadata_ready(meta: Json) -> None:
                    if meta and not parental.visible({**view.meta, **meta}):
                        view.loaded(meta, progress, saved)
                        view.play_button.set_sensitive(False)
                        view.trakt_watchlist.set_visible(False)
                        view.message("This title is above this profile's age limit.")
                    elif meta:
                        view.loaded(meta, progress, saved)
                        self.enrich_details(view)
                        self.load_details_ratings(view, profile)
                        self.load_details_extras(view, profile)
                        if type_ == "series" and not view.seasons:
                            view.offer_retry("No episodes available.", retry)
                    else:
                        unavailable("No addon returned details for this title.")

                if resolved is not None and not refresh:
                    metadata_ready(resolved)
                    return

                self.track_details_job(self.submit_browse(
                    profile, current, lambda: find_meta(self.addon_client, addons, type_, item_id,
                                                       refresh=refresh),
                    metadata_ready, unavailable))

            self.track_details_job(self.submit_browse(
                profile, current, local, local_ready, lambda error: view.offer_retry(error, retry)))

        load()

    def hydrate_card(self, profile: ProfileData, scroll: ScrollBody, card: PosterCard) -> None:
        """Fill a card made from bare ids (Trakt) with artwork from the addons, when shown."""
        type_, item_id = card.meta["type"], card.meta["id"]
        subtitle = str(card.meta.get("releaseInfo") or "")

        def job() -> Json:
            return find_meta(self.addon_client, profile.list_addons(), type_, item_id)

        def done(meta: Json) -> None:
            if meta and card.get_root() is self:
                card.update(meta, subtitle, self.images, scroll)

        scroll.when_visible(card, lambda: self.submit_browse(
            profile, lambda: True, job, done, lambda _error: None))

    def load_details_extras(self, view: DetailsView, profile: ProfileData) -> None:
        """Cast and "More like this" from Trakt's public data (builds with Trakt)."""
        client = self.trakt.client
        meta = view.meta
        if not client.configured or meta.get("type") not in ("movie", "series"):
            return
        type_, item_id = meta["type"], str(meta.get("id") or "")

        def job() -> tuple[list[dict[str, str]], list[Json]]:
            return client.people(type_, item_id), client.related(type_, item_id)

        def done(result: tuple[list[dict[str, str]], list[Json]]) -> None:
            people, related = result
            view.set_people(people, self.open_person)
            view.set_related(related, self.open_details,
                             lambda scroll, card: self.hydrate_card(profile, scroll, card))

        self.track_details_job(self.submit_browse(
            profile, lambda: self.details is view, job, done,
            lambda error: log.info("Details extras: %s", error)))

    def open_person(self, person: dict[str, str]) -> None:
        profile = self.active_profile
        if profile is None:
            return
        self.last_focus[self.section()] = self.get_focus()
        client = self.trakt.client
        view = PersonView(person, self.images, self.open_details,
                          lambda scroll, card: self.hydrate_card(profile, scroll, card),
                          lambda: self.content_ready("Person"))
        self.person = view
        page = Adw.NavigationPage.new(view, person["name"])
        page.set_tag("Person")
        self.push_page(page, replacing=("Person",))

        def load() -> None:
            view.loading()
            self.submit_browse(profile, lambda: self.person is view,
                               lambda: client.credits(person["id"]), view.set_credits,
                               lambda error: view.failed(error, load))

        load()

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

    def load_ratings(self, profile: ProfileData, prefs: RatingsPrefs, meta: Json,
                     current: Callable[[], bool], done: Callable[[str], None],
                     failed: Callable[[str], None]) -> Future[str] | None:
        type_, imdb = str(meta.get("type", "")), str(meta.get("imdb_id") or meta.get("id", ""))
        if self.active_profile is not profile or not prefs.api_key \
                or not re.fullmatch(r"tt[0-9]+", imdb):
            return

        def fetch() -> str:
            return rating_line(self.mdblist.ratings(profile, prefs.api_key, type_, imdb))

        return self.submit_browse(profile, lambda: current() and self.mdblist_prefs == prefs,
                           fetch, done, failed)

    def load_details_ratings(self, view: DetailsView, profile: ProfileData) -> None:
        prefs = self.mdblist_prefs
        if not prefs.details or not prefs.api_key \
                or not re.fullmatch(r"tt[0-9]+", str(view.meta.get("imdb_id") or view.meta.get("id", ""))):
            return
        view.show_ratings("Loading extra ratings…")
        self.track_details_job(self.load_ratings(
            profile, prefs, view.meta, lambda: self.details is view,
            view.show_ratings, lambda error: view.show_ratings(
                error, lambda: self.load_details_ratings(view, profile))))

    def enrich_metadata(self, profile: ProfileData, prefs: MetadataPrefs, meta: Json) -> Json:
        type_, imdb = str(meta.get("type", "")), str(meta.get("imdb_id") or meta.get("id", ""))
        tmdb, fanart = {}, {}
        if prefs.tmdb_key:
            try:
                tmdb = self.tmdb.enrich(prefs.tmdb_key, type_, imdb, prefs.artwork_language)
            except MetadataError as error:
                log.info("TMDB: %s", error)
        if prefs.fanart_key:
            try:
                fanart = self.fanart.artwork(profile, prefs.fanart_key, type_, imdb,
                                             prefs.artwork_language, prefs.fanart_personal_key)
            except MetadataError as error:
                log.info("Fanart.tv: %s", error)
        return merge_providers(meta, tmdb, fanart, prefs.preferred_artwork)

    def enrich_details(self, view: DetailsView, original: Json | None = None) -> None:
        prefs, profile = self.metadata_prefs, self.active_profile
        if profile is None or not (prefs.tmdb_key or prefs.fanart_key):
            return
        original = dict(view.meta) if original is None else original
        type_, imdb = str(original.get("type", "")), str(original.get("imdb_id") or original.get("id", ""))
        if not re.fullmatch(r"tt[0-9]+", imdb):
            return
        jobs: dict[str, Callable[[], Json]] = {}
        if prefs.tmdb_key:
            jobs["tmdb"] = lambda: self.tmdb.enrich(
                prefs.tmdb_key, type_, imdb, prefs.artwork_language)
        if prefs.fanart_key:
            jobs["fanart"] = lambda: self.fanart.artwork(
                profile, prefs.fanart_key, type_, imdb, prefs.artwork_language,
                prefs.fanart_personal_key)
        results: dict[str, Json] = {}
        errors: dict[str, str] = {}
        view.show_artwork_status("Loading extra metadata and artwork…")

        def ready(source: str, result: Json, error: str = "") -> None:
            results[source] = result
            if error:
                errors[source] = error
            enriched = merge_providers(original, results.get("tmdb", {}), results.get("fanart", {}),
                                       prefs.preferred_artwork)
            if enriched != view.meta:
                view.meta = enriched
                view.render_hero()
                if not parental.visible(view.meta):
                    view.play_button.set_sensitive(False)
                    view.trakt_watchlist.set_visible(False)
                    view.message("This title is above this profile's age limit.")
            if len(results) == len(jobs):
                retry = (lambda: self.enrich_details(view, original)) if errors else None
                view.show_artwork_status(" ".join(errors.values()), retry)

        for source, job in jobs.items():
            self.track_details_job(self.submit_browse(
                profile, lambda: self.details is view and self.metadata_prefs == prefs,
                job, lambda data, source=source: ready(source, data),
                lambda error, source=source: ready(source, {}, error)))

    def open_profiles(self) -> None:
        self.refresh_profiles(self.profiles)
        self.nav.push_by_tag("Profiles")

    def refresh_profiles(self, profiles: list[Profile]) -> None:
        self.profiles = profiles
        active_id = self.active_profile.profile_id if self.active_profile is not None else None
        if not any(profile.id == active_id for profile in profiles):
            self.choose_initial_profile(profiles, {})
            return
        buttons = [self.button("Add profile", self.add_profile)]
        for profile in profiles:
            button = avatar(profile, active=profile.id == active_id, assets=self.avatar_assets)
            button.connect("clicked", self.profile_actions, profile)
            buttons.append(button)
        self.build_page("Profiles", buttons, grid=True)

    def show_popover(self, anchor: Gtk.Widget, content: Gtk.Widget, focus: Gtk.Widget, *,
                     title: str = "", message: str = "") -> None:
        """Open a centred TV dialog. Back or closing it returns focus to ``anchor``."""
        self.close_popover()
        self.reset_exit()
        if isinstance(content, TextForm):
            pop = TextDialog(content, title=title, message=message)
            content.cancel.connect("clicked", lambda _: self.close_popover())
        elif isinstance(content, ModalPanel):
            pop = content
        else:
            pop = TVDialog(content, title=title, message=message)
        self.popover = pop
        self.scrim.set_visible(True)

        def closed(widget: TVDialog | ModalPanel) -> None:
            widget.disconnect(handler)
            if isinstance(widget, ModalPanel):
                self.stage.remove_overlay(widget)
                self.content_layer.set_sensitive(True)
            else:
                widget.unparent()
            if self.popover is widget:
                self.popover = None
                self.scrim.set_visible(False)
                if not (anchor.get_root() is self and anchor.get_mapped() and anchor.grab_focus()):
                    self.restore_focus()
            if self.title_link_dialog is widget:
                self.title_link_dialog = None
                if self.title_cancel is not None:
                    self.title_cancel.set()
            if self.pending_title_link is not None:
                GLib.idle_add(self.open_pending_title)

        handler = pop.connect("closed", closed)
        if isinstance(pop, ModalPanel):
            self.content_layer.set_sensitive(False)
            self.stage.add_overlay(pop)
        else:
            pop.set_parent(self.dialog_host)
            pop.place()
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
        ), menu=True), dialog_button("Color", lambda: self.pick_profile_color(anchor, profile),
                                     menu=True)]
        items.append(dialog_button("Avatar…", lambda: self.choose_avatar(anchor, profile),
                                   menu=True))
        if len(self.profiles) > 1:
            items.append(dialog_button("Delete", lambda: self.confirm(
                anchor, f"Delete {profile.name}?", "Delete",
                lambda: self.change_profiles(lambda: self.database.delete_profile(profile.id)),
                detail="Their addons, progress, library and settings are removed."
            ), destructive=True, menu=True))
        self.show_popover(anchor, menu_list(items), switch, title=profile.name)

    def pick_profile_color(self, anchor: Gtk.Widget, profile: Profile) -> None:
        self.close_popover()
        items = [dialog_button(("✓ " if value == profile.color.lower() else "") + name,
                               lambda value=value: self.change_profiles(
                                   lambda: self.database.set_profile_color(profile.id, value)),
                               menu=True)
                 for name, value in AVATAR_COLORS]
        current = next((item for item, (_, value) in zip(items, AVATAR_COLORS)
                        if value == profile.color.lower()), items[0])
        self.show_popover(anchor, menu_list(items), current, title=f"{profile.name}'s color")

    def add_profile(self) -> None:
        self.edit_profile(self.cards["Profiles"][0], "", self.database.add_profile)

    def edit_profile(self, anchor: Gtk.Widget, name: str,
                     change: Callable[[str], object]) -> None:
        if self.busy:
            return
        self.close_popover()
        body, focus = text_editor(name, lambda value: self.change_profiles(lambda: change(value)))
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
        self.run_db(lambda: (self.database.restore(), self.read_startup()),
                    lambda result: self.choose_initial_profile(*result))

    def check_idle(self) -> bool:
        if self.closed:
            return GLib.SOURCE_REMOVE
        if (not self.ambient.active and self.popover is None and ambient_due(
                self.ambient_prefs, time.monotonic() - self.last_input,
                self.playback is not None)):
            if self.music_active:
                self.start_music_ambient()
                return GLib.SOURCE_CONTINUE
            artwork = [self.stage_url] if self.stage_url else []
            if self.home is not None:
                artwork += [str(card.meta.get("background") or "") for row in self.home.rows
                            for card in row.buttons if isinstance(card, PosterCard)]
            self.ambient.start(self.ambient_prefs, artwork)
        return GLib.SOURCE_CONTINUE

    def on_close(self, *_args: object) -> bool:
        self.stop_music()
        self.music_player.close()
        self.music_reports.shutdown(wait=False)
        self.closed = True
        self.close_popover()
        if self.title_cancel is not None:
            self.title_cancel.set()
        self.title_worker.shutdown(wait=False, cancel_futures=True)
        self.clear_details_jobs()
        if self.search is not None:
            self.search.cancel()
        self.stop_playback()
        if self.home is not None:
            self.home.hero.cancel_requests()
        self.display_worker.submit(self.afr.restore)
        self.display_worker.shutdown(wait=False)
        self.trakt.close()
        if self.simkl_timer:
            GLib.source_remove(self.simkl_timer)
        self.simkl_worker.submit(self.simkl.close)
        self.simkl_worker.shutdown(wait=False)
        self.stop_phone_setup()
        self.worker.shutdown(wait=False)
        if self.addon_job is not None:
            self.addon_job.cancel()
        self.images.close()
        self.browse_worker.shutdown(wait=False, cancel_futures=True)

        def close_clients() -> None:
            self.worker.shutdown(wait=True)
            self.browse_worker.shutdown(wait=True)
            self.title_worker.shutdown(wait=True)
            self.trakt.finish_close()
            self.skip_provider.close()
            self.subtitle_cache.close()
            if self.local is not None:
                self.local.close()
            self.addon_client.close()
            self.mdblist.close()
            self.fanart.close()
            self.tmdb.close()
            self.images.finish_close()

        self.addon_worker.submit(close_clients)
        self.addon_worker.shutdown(wait=False)
        self.remote.close()
        Gtk.StyleContext.remove_provider_for_display(self.get_display(), self.css)
        return False
