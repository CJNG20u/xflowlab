"""The Addons page: list, install, configure, check, reorder (mixin of CinemaWindow)."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from concurrent.futures import Future
from typing import TypeVar

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from ..addons import (  # noqa: E402
    AddonError, configure_url, display_url, duplicate, manifest_url, stored_manifest,
)
from ..db import Addon, ProfileData  # noqa: E402
from .. import layout  # noqa: E402

from ..views.common import (  # noqa: E402
    ScrollBody, skeleton,
)

from ..views.text_input import text_editor  # noqa: E402
from ..views.tv import (  # noqa: E402
    action_row, dialog_button, qr_picture, qr_png,
)

Result = TypeVar("Result")

log = logging.getLogger("src.window")

from .settings import addon_name  # noqa: E402


class AddonsController:
    """Mixed into CinemaWindow; uses its state (database, workers, pages, popovers)."""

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
        body, focus = text_editor(
            value, lambda text: self.install_addon(text, replace),
            placeholder="https://…/manifest.json", max_length=0, masked=True,
            purpose=Gtk.InputPurpose.URL, submit="Save" if replace else "Install",
        )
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
