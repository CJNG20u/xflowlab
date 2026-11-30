"""Settings panel panes, sub-pages and their dialogs (mixin of CinemaWindow)."""
from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import asdict, replace
from pathlib import Path
from urllib.parse import urlsplit
from typing import TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from ..addons import (  # noqa: E402
    TIMEOUT, TIMEOUT_SETTING, TIMEOUTS, AddonError, duplicate, manifest_url, stored_manifest,
)
from ..app_info import VERSION, build_commit, log_path  # noqa: E402
from ..db import CINEMETA, Addon, ProfileData  # noqa: E402
from ..home_rows import CONTINUE, SETTING, WATCHLIST, RowLayout, collection_row_key  # noqa: E402
from ..subtitles import SETTING as SUBTITLE_SETTING, SubtitleStyle, color_name  # noqa: E402
from .. import layout  # noqa: E402
from ..theme import THEMES, Appearance, accent_hex  # noqa: E402

from ..views.home import catalog_rows  # noqa: E402
from ..views.profiles import entry_keys, name_editor  # noqa: E402

from ..views.settings import SUBTITLE_SIZES, subtitle_scale  # noqa: E402
from ..views.settings_hub import SettingGroup, SettingRow  # noqa: E402
from ..views.tv import (  # noqa: E402
    action_row, dialog_button, menu_list, pin_pad, qr_picture, qr_png,
)
from ..library_logic import RECENT, UP_NEXT, UPCOMING  # noqa: E402
from ..fanart import valid_key as valid_fanart_key  # noqa: E402
from ..trakt import DISCOVER_NAMES, TraktError  # noqa: E402
from ..mdblist import (  # noqa: E402
    SETTING as RATINGS_SETTING, RatingsPrefs, valid_key as valid_ratings_key,
)
from ..simkl import (  # noqa: E402
    QUEUE as SIMKL_QUEUE, SETTING as SIMKL_SETTING, STATUS as SIMKL_STATUS,
    Account as SimklAccount, save_account as save_simkl_account,
)
from ..external_subtitles import (  # noqa: E402
    SETTING as SUBS_SETTING, HI_MODES, NAMES as LANGUAGE_NAMES, SubtitlePrefs, language_name,
)
from .. import diagnostics, sync_queue, updates  # noqa: E402
from ..ambient_prefs import (  # noqa: E402
    MODES as AMBIENT_MODES, SETTING as AMBIENT_SETTING, TIMEOUTS as AMBIENT_TIMEOUTS,
    AmbientPrefs,
)
from .. import parental  # noqa: E402
from ..phone_setup import Changes, PhoneSetup  # noqa: E402
from .. import local_source  # noqa: E402
from ..metadata import (  # noqa: E402
    ARTWORK_LANGUAGES, SETTING as METADATA_SETTING, MetadataPrefs, valid_key,
)
from ..skip_segments import (  # noqa: E402
    MODES as SKIP_MODES, SETTING as SKIP_SETTING,
    SkipPrefs,
)
from ..av_settings import (  # noqa: E402
    AUDIO_DELAYS, BOOSTS, CHANNELS, DEINTERLACE, HWDEC, HWDEC_SETTING, PASSTHROUGH, SCALING,
    SETTING as AV_SETTING, TONE_MAPPING, ZOOMS, AVPrefs, cycle, hwdec_mode,
)
from ..playback_prefs import (  # noqa: E402
    SETTING as PLAYBACK_SETTING, PlaybackPrefs,
)
from ..stream_selector import (  # noqa: E402
    SETTING as SMART_SETTING, StreamPrefs, size_label,
)

Result = TypeVar("Result")

log = logging.getLogger("src.window")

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



class SettingsController:
    """Mixed into CinemaWindow; uses its state (database, workers, pages, popovers)."""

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

        def read() -> tuple[list[tuple[str, str]], RowLayout, str, bool]:
            names = [(CONTINUE, "Continue Watching"), (UP_NEXT, "Up Next"),
                     (UPCOMING, "Upcoming Episodes"),
                     (RECENT, "Recently Watched")]
            list_error = ""
            retry_lists = False
            if configured or SimklAccount.load(profile.get_setting(SIMKL_SETTING)).signed_in:
                names.append((WATCHLIST, "Watchlist"))
            if configured:
                names.extend(DISCOVER_NAMES.items())
                if profile.get_trakt_auth() is not None:
                    try:
                        lists = self.trakt.client.custom_lists(profile)
                    except TraktError as exc:
                        list_error = str(exc)
                        retry_lists = True
                    else:
                        names.extend(lists)
                        if not lists:
                            list_error = "No custom lists on Trakt."
            names.extend((collection_row_key(item.id, item.favorite), item.name)
                         for item in profile.list_collections())
            names.extend((key, name) for key, name, _, _ in catalog_rows(profile.list_addons()))
            return names, RowLayout.load(profile.get_setting(SETTING)), list_error, retry_lists

        def failed(error: str) -> None:
            retry = self.button("Retry", lambda: self.load_home_rows(selected))
            self.build_page("Home rows", [retry], vertical=True, note=error)
            retry.grab_focus()

        self.submit_browse(profile, lambda: self.section() == "Home rows", read,
                           lambda result: self.render_home_rows(result, selected), failed)

    def render_home_rows(self, result: tuple[list[tuple[str, str]], RowLayout, str, bool] | None,
                         selected: str = "") -> None:
        if result is None:
            self.build_page("Home rows", [self.button("Back", self.handle_back)],
                            note="Loading rows…", vertical=True)
            return
        names, layout, list_error, retry_lists = result
        labels = dict(names)
        order = layout.arrange(labels)
        buttons = []
        focus = None
        for key in order:
            state = "Shown" if layout.visible(key) else "Hidden"
            button = Gtk.Button(label=f"{labels[key]} · {state}")
            button.connect("clicked", self.home_row_actions, key, order, layout)
            buttons.append(button)
            if key == selected:
                focus = button
        note = list_error or "Choose a row to show, hide or move it."
        if retry_lists:
            def retry() -> None:
                retry_button.set_label("Loading Trakt lists…")
                retry_button.set_sensitive(False)
                self.load_home_rows(selected)

            retry_button = self.button("Retry Trakt lists", retry)
            buttons.insert(0, retry_button)
        self.build_page("Home rows", buttons, vertical=True, note=note)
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
                "ratings": RatingsPrefs.load(profile.get_setting(RATINGS_SETTING)),
                "simkl": SimklAccount.load(profile.get_setting(SIMKL_SETTING)),
                "simkl_status": sync_state(profile.get_setting(SIMKL_STATUS)),
                "simkl_queue": len(sync_queue.load(profile.get_setting(SIMKL_QUEUE))),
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
            prefs = values.get("metadata")
            if isinstance(prefs, MetadataPrefs) and self.metadata_prefs != prefs:
                self.metadata_prefs = prefs
                if self.home is not None and self.home.profile is profile:
                    self.home.hero.refresh_artwork()
            timeout = values.get("addon_timeout")
            self.addon_client.timeout = timeout if timeout in TIMEOUTS else TIMEOUT
            self.render_settings()

        def failed(error: str) -> None:
            self.notify(error)
            if self.section() == "Settings" and not self.settings_values:
                self.settings_hub.set_rows(self.settings_hub.current, [
                    SettingRow("Retry", "", action=lambda _: self.load_settings_values())], error)

        self.submit_browse(profile, lambda: True, read, loaded, failed)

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
            ]), self.simkl_group(values)],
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

    def metadata_group(self, values: dict[str, object]) -> SettingGroup:
        stored = values.get("metadata")
        prefs = stored if isinstance(stored, MetadataPrefs) else MetadataPrefs()

        def store(updated: MetadataPrefs) -> None:
            self.save_setting(METADATA_SETTING, updated.dump())

        def edit(button: Gtk.Button) -> None:
            def save(text: str) -> None:
                if not valid_key(text):
                    self.notify("That doesn't look like a TMDB key or read access token.")
                    return
                self.close_popover()
                store(replace(prefs, tmdb_key=text.strip()))

            body, focus = name_editor("", save, placeholder="TMDB API key", comma=False,
                                      symbols="-._", max_length=512, masked=True)
            self.show_popover(button, body, focus, title="TMDB key",
                              message="Free from themoviedb.org → Settings → API. Long keys are "
                                      "easier with Set up from phone.")

        rows = [SettingRow("TMDB", "Optional: ratings, age ratings, logos, directors and "
                           "studios from The Movie Database", prefs.masked,
                           icon="dialog-password-symbolic", action=edit)]
        if prefs.tmdb_key:
            rows.append(SettingRow("Remove TMDB key", "", action=lambda _: store(
                replace(prefs, tmdb_key=""))))

        def edit_fanart(button: Gtk.Button) -> None:
            def save(text: str) -> None:
                if not valid_fanart_key(text):
                    self.notify("Enter a valid Fanart.tv project API key.")
                    return
                self.close_popover()
                store(replace(prefs, fanart_key=text.strip()))

            body, focus = name_editor("", save, placeholder="Fanart.tv project API key",
                                      symbols="-_", max_length=128, masked=True)
            self.show_popover(button, body, focus, title="Fanart.tv key",
                              message="Enter your project API key from fanart.tv.")

        rows.append(SettingRow("Fanart.tv", "Optional transparent logos, posters and backdrops",
                               prefs.fanart_masked, icon="dialog-password-symbolic",
                               action=edit_fanart))
        if prefs.fanart_key:
            rows.append(SettingRow("Remove Fanart.tv key", "", action=lambda _: store(
                replace(prefs, fanart_key=""))))
        if prefs.tmdb_key or prefs.fanart_key:
            available = ["Addon first"]
            if prefs.tmdb_key:
                available.append("TMDB first")
            if prefs.fanart_key:
                available.append("Fanart.tv first")
            priority = prefs.preferred_artwork
            rows.extend([
                SettingRow("Artwork", "Preferred provider for logos, posters and backdrops", priority,
                           action=lambda _: store(replace(prefs, artwork=cycle(available, priority)))),
                SettingRow("Artwork language", "Preferred language for TMDB and Fanart.tv",
                           ARTWORK_LANGUAGES[prefs.artwork_language],
                           action=lambda _: store(replace(prefs, artwork_language=cycle(
                               list(ARTWORK_LANGUAGES), prefs.artwork_language)))),
            ])
        rows.extend(self.rating_settings(values))
        return SettingGroup("Metadata", rows)

    def rating_settings(self, values: dict[str, object]) -> list[SettingRow]:
        stored = values.get("ratings")
        prefs = stored if isinstance(stored, RatingsPrefs) else RatingsPrefs()

        def store(updated: RatingsPrefs) -> None:
            profile = self.active_profile
            if profile is None:
                return

            def saved(_: None) -> None:
                if self.active_profile is not profile:
                    return
                self.mdblist_prefs = updated
                if self.home is not None and self.home.profile is profile:
                    self.home.hero.refresh_ratings()
                self.load_settings_values()

            self.run_db(lambda: profile.set_setting(RATINGS_SETTING, updated.dump()), saved)

        def edit(button: Gtk.Button) -> None:
            def save(text: str) -> None:
                if not valid_ratings_key(text):
                    self.notify("Enter a valid MDBList API key.")
                    return
                self.close_popover()
                store(replace(prefs, api_key=text.strip()))

            body, focus = name_editor("", save, placeholder="MDBList API key", symbols="-_",
                                      max_length=128, masked=True)
            self.show_popover(button, body, focus, title="MDBList key",
                              message="Get your API key from mdblist.com → Preferences → API.")

        rows = [SettingRow("MDBList", "Optional ratings from Rotten Tomatoes, Metacritic and Letterboxd",
                           prefs.masked, icon="dialog-password-symbolic", action=edit)]
        if prefs.api_key:
            rows.extend([
                SettingRow("MDBList ratings in Home hero", "", switch=prefs.hero,
                           action=lambda _: store(replace(prefs, hero=not prefs.hero))),
                SettingRow("MDBList ratings in Details", "", switch=prefs.details,
                           action=lambda _: store(replace(prefs, details=not prefs.details))),
                SettingRow("Remove MDBList key", "", action=lambda _: store(
                    replace(prefs, api_key=""))),
            ])
        return rows

    def sync_local_addon(self, profile: ProfileData, config: local_source.Config) -> None:
        """Keep the built-in addon installed with the current link and catalogs (worker)."""
        if self.local is None:
            return
        info = local_source.manifest(config)
        url = self.local.url
        installed = next((addon for addon in profile.list_addons()
                          if (stored_manifest(addon) or {}).get("id") == info["id"]), None)
        if installed is None:
            if config.active:
                profile.install_addon(url, json.dumps(info))
        elif installed.url != url:
            profile.replace_addon(installed.url, url, json.dumps(info))
        else:
            profile.update_addon_manifest(installed, json.dumps(info))
        GLib.idle_add(self.local_changed)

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
            self.sync_local_addon(profile, config)

        def done(_: None) -> None:
            if self.active_profile is not profile:
                return
            self.local_config = config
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
        local, profile = self.local, self.active_profile
        if local is None or profile is None:
            return
        server = server if "://" in server else "http://" + server

        def job() -> local_source.Config:
            account = local_source.jellyfin_sign_in(local.session, server, user, password,
                                                    local.device_id, VERSION)
            current = local_source.Config.load(profile.get_setting(local_source.SETTING))
            config = local_source.Config(current.folders, account)
            profile.set_setting(local_source.SETTING, config.dump())
            self.sync_local_addon(profile, config)
            return config

        def finished(future: Future) -> bool:
            if self.closed or self.active_profile is not profile or future.cancelled():
                return GLib.SOURCE_REMOVE
            error = future.exception()
            if isinstance(error, local_source.JellyfinError):
                self.notify(str(error))
            elif error is not None:
                self.notify("Couldn't sign in to Jellyfin.")
            else:
                self.local_config = future.result()
                self.notify("Connected to Jellyfin. Its rows appear on Home.")
                self.load_settings_values()
            return GLib.SOURCE_REMOVE

        self.browse_worker.submit(job).add_done_callback(
            lambda future: GLib.idle_add(finished, future))

    def start_phone_setup(self, anchor: Gtk.Widget) -> None:
        self.stop_phone_setup()
        profile = self.active_profile
        if profile is None:
            return
        installed = [str(name) for _, name, _, _ in self.settings_values.get("addon_list") or []]
        try:
            phone = PhoneSetup(lambda changes: GLib.idle_add(
                self.phone_changes, phone, profile, changes), installed)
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

    def phone_changes(self, phone: PhoneSetup, profile: ProfileData, changes: Changes) -> bool:
        """Changes typed on the phone: shown on the TV, applied only after OK here."""
        if self.phone is not phone or self.active_profile is not profile or self.closed:
            return GLib.SOURCE_REMOVE
        self.stop_phone_setup()
        self.close_popover()

        def apply() -> None:
            self.close_popover()
            if self.active_profile is not profile:
                return

            def job() -> tuple[list[str], local_source.Config]:
                config = local_source.Config.load(profile.get_setting(local_source.SETTING))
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
                    elif path not in config.folders:
                        config = local_source.Config(
                            [*config.folders, path], config.jellyfin)
                if changes.jellyfin_server and self.local is not None:
                    try:
                        account = local_source.jellyfin_sign_in(
                            self.local.session, changes.jellyfin_server, changes.jellyfin_user,
                            changes.jellyfin_password, self.local.device_id, VERSION)
                        config = local_source.Config(config.folders, account)
                    except local_source.JellyfinError as error:
                        problems.append(str(error))
                if changes.folders or changes.jellyfin_server:
                    profile.set_setting(local_source.SETTING, config.dump())
                    self.sync_local_addon(profile, config)
                if changes.simkl_client_id:
                    account = SimklAccount.load(profile.get_setting(SIMKL_SETTING))
                    if account.client_id != changes.simkl_client_id:
                        save_simkl_account(profile, SimklAccount(changes.simkl_client_id))
                if (changes.tmdb_key or changes.fanart_key or changes.artwork_priority
                        or changes.artwork_language):
                    current = MetadataPrefs.load(profile.get_setting(METADATA_SETTING))
                    updated = replace(current, tmdb_key=changes.tmdb_key or current.tmdb_key,
                                      fanart_key=changes.fanart_key or current.fanart_key,
                                      artwork=changes.artwork_priority or current.artwork,
                                      artwork_language=changes.artwork_language
                                      or current.artwork_language)
                    profile.set_setting(METADATA_SETTING, updated.dump())
                if changes.resolution:
                    smart = StreamPrefs.load(profile.get_setting(SMART_SETTING))
                    profile.set_setting(SMART_SETTING, {**smart.dump(),
                                                        "resolution": changes.resolution})
                return problems, config

            def done(result: tuple[list[str], local_source.Config]) -> None:
                if self.active_profile is not profile:
                    return
                problems, self.local_config = result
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
            return diagnostics.export(path, facts, log_path())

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
        profile = self.active_profile

        def clear() -> None:
            self.addon_client.clear_disk_cache()
            if profile is not None:
                self.mdblist.clear_cache(profile)
                self.fanart.clear_cache(profile)

        self.run_db(clear, lambda _: self.notify("Metadata cache cleared."))

    def remove_cached_images(self) -> None:
        self.close_popover()
        self.run_db(self.images.clear, lambda _: self.notify("Image cache cleared."))
