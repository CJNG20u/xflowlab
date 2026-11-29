"""Profile-scoped Home rows and catalog loading."""
from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from gi.repository import Gtk

from ..addons import AddonClient, AddonError, Json, home_catalogs, stored_manifest
from ..db import Addon, ProfileData, Progress
from ..images import ImageLoader
from .common import PosterCard, ScrollBody, label, string

Job = Callable[[Callable, Callable, Callable[[str], None]], None]


def resumable(progress: Progress) -> bool:
    return not progress.watched and progress.position_s > 0


def continue_items(progress: Iterable[Progress]) -> list[Progress]:
    latest = {}
    for item in progress:
        if resumable(item):
            latest.setdefault((item.type, item.meta_id), item)
    return list(latest.values())


def find_meta(client: AddonClient, addons: list[Addon], type_: str, item_id: str) -> Json:
    results = client.query(addons, "meta", type_, item_id)
    error = None
    try:
        for result in results:
            if isinstance(result.data, dict) and result.data:
                return {**result.data, "id": item_id, "type": type_}
            if result.error:
                error = result.error
    finally:
        results.close()
    if error is not None:
        raise error
    return {}


@dataclass
class Row:
    box: Gtk.Box
    items: Gtk.Box
    scroll: ScrollBody
    buttons: list[Gtk.Button]
    status: Gtk.Label

    def clear(self) -> None:
        while child := self.items.get_first_child():
            self.items.remove(child)
        self.buttons.clear()

    def append(self, button: Gtk.Button) -> None:
        self.items.append(button)
        self.buttons.append(button)

    def message(self, text: str) -> None:
        self.status.set_label(text)
        self.status.set_visible(bool(text))


class HomeView(Gtk.Box):
    def __init__(self, profile: ProfileData, client: AddonClient, images: ImageLoader,
                 submit: Job, open_details: Callable[[PosterCard], None],
                 focus_ready: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.profile = profile
        self.client = client
        self.images = images
        self.submit = submit
        self.open_details = open_details
        self.focus_ready = focus_ready
        self.rows: list[Row] = []
        self.append(label("Home", "section-title"))
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.scroll = ScrollBody(self.body)
        self.append(self.scroll)
        self.continue_row = self.make_row("Continue Watching", self.body)
        self.catalogs = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        self.body.append(self.catalogs)
        self.load()

    def make_row(self, name: str, parent: Gtk.Box) -> Row:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.append(label(name, "row-title"))
        status = label("")
        box.append(status)
        items = Gtk.Box(spacing=12, margin_start=5, margin_end=5, margin_top=5, margin_bottom=5)
        scroll = ScrollBody(items, horizontal=True)
        box.append(scroll)
        parent.append(box)
        row = Row(box, items, scroll, [], status)
        self.rows.append(row)
        return row

    def focus_rows(self) -> list[list[Gtk.Button]]:
        # Traverse the display order, including manifests that completed out of order.
        buttons = {row.box: row.buttons for row in self.rows if row.buttons}
        rows = [self.continue_row.buttons]
        group = self.catalogs.get_first_child()
        while group is not None:
            child = group.get_first_child()
            while child is not None:
                if child in buttons:
                    rows.append(buttons[child])
                child = child.get_next_sibling()
            group = group.get_next_sibling()
        return [row for row in rows if row]

    def load(self) -> None:
        self.continue_row.clear()
        self.continue_row.message("Loading progress…")
        self.submit(lambda: (self.profile.list_addons(), self.profile.list_progress()),
                    self.populate, lambda error: self.retry(self.continue_row, error, self.load))

    def populate(self, result: tuple[list[Addon], list[Progress]]) -> None:
        addons, progress = result
        self.update_continue(addons, progress)
        enabled = [addon for addon in addons if addon.enabled]
        if not enabled:
            self.catalogs.append(label("No enabled addons."))
        for addon in enabled:
            group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
            self.catalogs.append(group)
            manifest = stored_manifest(addon)
            if manifest is None:
                row = self.make_row("Addon catalogs", group)
                self.load_manifest(addon, group, row)
            else:
                self.add_catalogs(addon, group, manifest)

    def load_manifest(self, addon: Addon, group: Gtk.Box, row: Row) -> None:
        row.clear()
        row.message("Loading addon catalogs…")

        def fetch() -> Json:
            manifest = self.client.fetch_manifest(addon.url)
            self.profile.update_addon_manifest(addon, json.dumps(manifest))
            return manifest

        def loaded(manifest: Json) -> None:
            group.remove(row.box)
            self.rows.remove(row)
            self.add_catalogs(addon, group, manifest)
            self.focus_ready()

        self.submit(fetch, loaded, lambda error: self.retry(
            row, error, lambda: self.load_manifest(addon, group, row)))

    def add_catalogs(self, addon: Addon, group: Gtk.Box, manifest: Json) -> None:
        for catalog in home_catalogs(manifest):
            name = string(catalog.get("name")) or catalog["id"]
            row = self.make_row(f"{name} · {manifest['name']}", group)
            row.box.set_size_request(-1, 280)
            pending = Gtk.Button(label="Load catalog")
            pending.set_valign(Gtk.Align.START)
            row.append(pending)

            def start(row: Row = row, catalog: Json = catalog,
                      pending: Gtk.Button = pending) -> None:
                if pending.get_label() == "Load catalog":
                    pending.set_label("Loading catalog…")
                    self.load_catalog(row, addon, catalog)

            pending.connect("clicked", lambda _, start=start: start())
            self.scroll.when_visible(row.box, start)
        self.focus_ready()

    def load_catalog(self, row: Row, addon: Addon, catalog: Json) -> None:
        if not row.buttons:
            row.append(Gtk.Button(label="Loading catalog…"))
        waiting = row.buttons[0]
        waiting.set_label("Loading catalog…")
        row.message("")

        def replace() -> bool:
            focused = waiting.has_focus()
            row.clear()
            return focused

        def loaded(metas: list[Json]) -> None:
            focused = replace()
            for meta in metas:
                item_id = string(meta.get("id"))
                if item_id:
                    self.poster(row, {**meta, "id": item_id, "type": catalog["type"]})
            row.message("" if row.buttons else "This catalog is empty.")
            if not row.buttons:
                row.box.set_size_request(-1, -1)
            if focused and row.buttons:
                row.buttons[0].grab_focus()
            self.focus_ready()

        def failed(error: str) -> None:
            focused = replace()
            row.message(error)
            button = Gtk.Button(label="Retry")

            def retry(_button: Gtk.Button) -> None:
                button.disconnect(handler)
                self.load_catalog(row, addon, catalog)

            handler = button.connect("clicked", retry)
            row.append(button)
            if focused:
                button.grab_focus()
            self.focus_ready()

        self.submit(lambda: self.client.catalog(addon.url, catalog["type"], catalog["id"]),
                    loaded, failed)

    def update_continue(self, addons: list[Addon], progress: list[Progress]) -> None:
        row = self.continue_row
        row.clear()
        items = continue_items(progress)
        row.message("" if items else "Nothing to resume.")
        for item in items:
            subtitle = "Resume"
            if item.duration_s > 0:
                subtitle += f" · {min(99, round(100 * item.position_s / item.duration_s))}%"
            card = self.poster(row, {"id": item.meta_id, "type": item.type}, subtitle)
            self.hydrate_poster(addons, row, card, item, subtitle)
        self.focus_ready()

    def hydrate_poster(self, addons: list[Addon], row: Row, card: PosterCard,
                       item: Progress, subtitle: str) -> None:
        def loaded(meta: Json) -> None:
            card.update(meta, subtitle, self.images, row.scroll)

        row.scroll.when_visible(card, lambda: self.submit(
            lambda: find_meta(self.client, addons, item.type, item.meta_id), loaded, lambda _: None))

    def poster(self, row: Row, meta: Json, subtitle: str = "") -> PosterCard:
        card = PosterCard(meta, self.images, row.scroll, subtitle=subtitle)
        card.connect("clicked", self.open_details)
        row.append(card)
        return card

    def retry(self, row: Row, error: str, callback: Callable[[], None]) -> None:
        row.message(error)
        button = Gtk.Button(label="Retry")
        button.connect("clicked", lambda _: callback())
        row.append(button)
        self.focus_ready()
