"""Profile-scoped Home rows and catalog loading."""
from __future__ import annotations

import json
from datetime import datetime
from collections.abc import Callable, Iterable
from concurrent.futures import Future

from gi.repository import GLib, Gtk

from ..addons import AddonClient, AddonError, Json, home_catalogs, stored_manifest
from ..db import Addon, MediaCollection, ProfileData, Progress
from ..home_rows import (
    COLLECTION_PREFIX, CONTINUE, FAVORITES, SETTING, TRAKT_LIST_PREFIX, WATCHLIST, RowLayout,
    catalog_key, collection_row_key,
)
from ..images import ImageLoader
from ..library_logic import (
    RECENT, UP_NEXT, UPCOMING, air_label, collection_view_key, followed_series, library_meta,
    load_view, next_episode, recently_watched, sort_items, up_next_candidates, upcoming_episodes,
    watch_states,
)
from ..simkl import SETTING as SIMKL_SETTING, Account as SimklAccount
from ..trakt import DISCOVER_NAMES, DISCOVER_ROWS, TraktClient, cached_snapshot, list_progress, merge_progress
from .. import layout, parental
from .common import (
    Job, PosterCard, Row, ScrollBody, SeeAllCard, WideCard, label, make_row, scroll_to, string,
)
from .hero import MIN_WINDOW_HEIGHT, Hero


def resumable(progress: Progress) -> bool:
    return not progress.watched and progress.position_s > 0


def continue_items(progress: Iterable[Progress]) -> list[Progress]:
    latest = {}
    for item in progress:
        if resumable(item):
            latest.setdefault((item.type, item.meta_id), item)
    return list(latest.values())


def row_title(catalog: Json, addon_name: str) -> str:
    """"Popular - Movie" rather than "Popular · Cinemeta"; other addons keep their name."""
    name = string(catalog.get("name")) or catalog["id"]
    kind = {"movie": "Movie", "series": "Series"}.get(catalog["type"], catalog["type"].title())
    if kind.lower() not in name.lower():
        name = f"{name} - {kind}"
    return name if addon_name == "Cinemeta" else f"{name} · {addon_name}"


def row_height() -> int:
    """Height a poster row needs before its posters arrive (keeps the page from jumping)."""
    size = layout.current
    return size.px(size.poster_height + 2 * size.focus_pad + 44)


def catalog_rows(addons: list[Addon]) -> list[tuple[str, str, Addon, Json]]:
    """(key, display name, addon, catalog) for every Home catalog of the enabled addons."""
    rows = []
    for addon in addons:
        manifest = stored_manifest(addon) if addon.enabled else None
        if manifest is None:
            continue
        for catalog in home_catalogs(manifest):
            rows.append((catalog_key(addon.url, catalog["type"], catalog["id"]),
                         row_title(catalog, manifest["name"]), addon, catalog))
    return rows


def find_meta(client: AddonClient, addons: list[Addon], type_: str, item_id: str,
              *, refresh: bool = False) -> Json:
    results = client.query(addons, "meta", type_, item_id, refresh=refresh)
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


class HomeView(Gtk.Box):
    def __init__(self, profile: ProfileData, client: AddonClient, images: ImageLoader,
                 submit: Job, open_details: Callable[[PosterCard], None],
                 focus_ready: Callable[[], None], *, trakt_configured: bool = False,
                 show_art: Callable[[str], None] = lambda _url: None,
                 see_all: Callable[[Addon, Json], None] | None = None,
                 discover: Callable[[str], list[Json]] | None = None,
                 trakt_client: TraktClient | None = None,
                 fetch_ratings: Callable[[Json, Callable[[str], None]], Future[str] | None] | None = None,
                 fetch_artwork: Callable[[Json, Callable[[Json], None]], Future[Json] | None] | None = None,
                 open_collection: Callable[[MediaCollection], None] | None = None
                 ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self.see_all = see_all
        self.open_collection = open_collection
        self.collection_rows: dict[str, tuple[Row, MediaCollection, list[Json]]] = {}
        self.collection_generation = 0
        self.profile = profile
        self.client = client
        self.images = images
        self.submit = submit
        self.open_details = open_details
        self.focus_ready = focus_ready
        self.rows: list[Row] = []
        self.keys: dict[Gtk.Widget, str] = {}
        self.layout = RowLayout()
        self.heading = label("Home", "section-title")
        self.append(self.heading)
        # The hero region is a fixed-height box (upper half of the screen) holding the text;
        # the rows scroll underneath it. The artwork itself is drawn by the window stage.
        self.hero_region = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, visible=False)
        self.hero = Hero(images, show_art, fetch_ratings=fetch_ratings,
                         fetch_artwork=fetch_artwork)
        self.hero_region.append(self.hero)
        self.append(self.hero_region)
        size = layout.current
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL,
                            spacing=size.px(size.row_spacing) - 2 * size.px(size.focus_pad))
        # Vertical scrolling is driven by focus (the focused row moves to the top), not by GTK.
        self.scroll = ScrollBody(self.body, follow_focus=False)
        self.append(self.scroll)
        self.continue_row = self.make_row("Continue Watching", self.body, CONTINUE)
        self.recent_row = self.make_row("Recently Watched", self.body, RECENT)
        self.recent_row.box.set_visible(False)
        self.upnext_row = self.make_row("Up Next", self.body, UP_NEXT)
        self.upnext_row.box.set_visible(False)
        self.upnext_key: list[tuple[str, str]] | None = None
        self.upcoming_row = self.make_row("Upcoming Episodes", self.body, UPCOMING)
        self.upcoming_row.box.set_visible(False)
        self.upcoming_key: list[str] | None = None
        self.trakt_configured = trakt_configured
        self.watchlist_row = self.make_row("Watchlist", self.body, WATCHLIST)
        self.watchlist_row.box.set_visible(trakt_configured)
        self.watchlist: list[Json] | None = None
        # Opt-in Trakt rows (trending, recommendations), filled on first show.
        self.discover = discover
        self.trakt_client = trakt_client
        self.custom_rows: list[Row] = []
        self.custom_generation = 0
        self.discover_rows: dict[str, Row] = {}
        self.trakt_generation = 0
        self.review_tickets: dict[int, object] = {}
        if trakt_configured and discover is not None:
            for key, name in DISCOVER_NAMES.items():
                row = self.make_row(name, self.body, key)
                row.box.set_visible(False)
                self.discover_rows[key] = row
        self.watchlist_retry: Gtk.Button | None = None
        self.watchlist_status = ""
        self.window_height = 0
        self.load()

    def set_window_height(self, height: int) -> None:
        """Show the hero only when the screen is tall enough to keep rows visible below it."""
        self.window_height = height
        shown = height >= MIN_WINDOW_HEIGHT and bool(self.hero.current)
        size = layout.current
        self.hero_region.set_visible(shown)
        self.hero_region.set_size_request(-1, round(height * size.hero_fraction) if shown else -1)
        self.hero.set_margin_top(round(height * size.hero_top))
        self.heading.set_visible(not shown)

    def preview(self, meta: Json, *, immediate: bool = False) -> None:
        self.hero.preview(meta, immediate=immediate)
        if not self.hero_region.get_visible():
            self.set_window_height(self.window_height)

    def row_of(self, widget: Gtk.Widget) -> Gtk.Widget | None:
        """The row box (direct child of the body) that contains ``widget``."""
        while widget is not None and widget.get_parent() is not self.body:
            widget = widget.get_parent()
        return widget

    def follow_focus(self, widget: Gtk.Widget) -> None:
        """Scroll so the focused card's row sits at the top of the rows area (heading visible).

        Horizontal scrolling inside the row is left to its viewport (scroll-to-focus).
        """
        box = self.row_of(widget)
        if box is None:
            return
        ok, bounds = box.compute_bounds(self.body)
        if not ok:
            return
        scroll_to(self.scroll.get_vadjustment(), bounds.get_y(), self.scroll)

    def make_row(self, name: str, parent: Gtk.Box, key: str = "",
                 after: Gtk.Widget | None = None) -> Row:
        row = make_row(name, parent)
        if after is not None:
            parent.reorder_child_after(row.box, after)
        if key:
            self.keys[row.box] = key
        self.rows.append(row)
        return row

    def focus_rows(self) -> list[list[Gtk.Button]]:
        # Follow the on-screen order, including rows inserted when a manifest loaded late.
        buttons = {row.box: row.buttons for row in self.rows if row.buttons}
        rows = []
        child = self.body.get_first_child()
        while child is not None:
            if child.get_visible() and child in buttons:
                rows.append(buttons[child])
            child = child.get_next_sibling()
        return rows

    def load(self) -> None:
        self.continue_row.clear()
        self.continue_row.loading("Loading progress…")
        self.render_watchlist_status()

        def snapshot() -> tuple[list[Addon], list[Progress], list[Json], RowLayout, bool]:
            remote, watchlist = cached_snapshot(self.profile)
            return (self.profile.list_addons(), merge_progress(self.profile.list_progress(), remote),
                    watchlist, RowLayout.load(self.profile.get_setting(SETTING)),
                    self.trakt_configured or SimklAccount.load(
                        self.profile.get_setting(SIMKL_SETTING)).signed_in)

        self.submit(snapshot, self.populate,
                    lambda error: self.retry(self.continue_row, error, self.load))

    def populate(self, result: tuple[list[Addon], list[Progress], list[Json], RowLayout, bool]) -> None:
        addons, progress, watchlist, layout, has_watchlist = result
        self.layout = layout
        self.update_watchlist(addons, watchlist)
        self.update_continue(addons, progress)
        self.update_recent(addons, progress)
        self.update_up_next(addons, progress)
        self.update_upcoming(addons, progress)
        enabled = [addon for addon in addons if addon.enabled]
        if not enabled:
            self.body.append(label("No enabled addons."))
        catalogs = {key: (addon, catalog) for key, _, addon, catalog in catalog_rows(enabled)}
        fixed = {CONTINUE: self.continue_row, UP_NEXT: self.upnext_row,
                 UPCOMING: self.upcoming_row, RECENT: self.recent_row}
        if has_watchlist:
            fixed[WATCHLIST] = self.watchlist_row
        else:
            self.watchlist_row.box.set_visible(False)
        fixed.update(self.discover_rows)
        previous: Gtk.Widget | None = None
        for key in layout.arrange([*fixed, *catalogs]):
            if key in fixed:
                box = fixed[key].box
                box.set_visible(layout.visible(key)
                                and (key not in (CONTINUE, UP_NEXT, UPCOMING, RECENT,
                                                 *self.discover_rows)
                                     or bool(fixed[key].buttons)))
                if key in self.discover_rows and layout.visible(key):
                    self.load_discover(addons, key)
                self.body.reorder_child_after(box, previous)
                previous = box
            elif layout.visible(key):
                addon, catalog = catalogs[key]
                previous = self.add_catalog(addon, catalog, self.addon_name(addon), previous).box
        for addon in enabled:
            if stored_manifest(addon) is None:
                row = self.make_row("Addon catalogs", self.body)
                self.load_manifest(addon, row)
        self.load_custom_lists(addons)
        self.load_collection_rows()
        self.focus_ready()

    def reorder_keyed_rows(self) -> None:
        boxes = {key: box for box, key in self.keys.items()}
        previous = None
        for key in self.layout.arrange(boxes):
            self.body.reorder_child_after(boxes[key], previous)
            previous = boxes[key]

    def load_collection_rows(self) -> None:
        if self.open_collection is None or not any(
                key == FAVORITES or key.startswith(COLLECTION_PREFIX) for key in self.layout.shown):
            return
        self.collection_generation += 1
        generation, row_layout, lock = self.collection_generation, self.layout, parental.current

        def read() -> dict[str, tuple[MediaCollection, list[Json]]]:
            output = {}
            states = watch_states(list_progress(self.profile))
            for collection in self.profile.list_collections():
                key = collection_row_key(collection.id, collection.favorite)
                if not row_layout.visible(key):
                    continue
                _, sort = load_view(self.profile.get_setting(collection_view_key(collection.id)))
                items = [library_meta(item) for item in self.profile.list_collection_items(
                    collection.id)]
                visible = [meta for meta in items if parental.allowed(meta, lock)]
                output[key] = (collection, sort_items(visible, sort, states)[:24])
            return output

        def loaded(rows: dict[str, tuple[MediaCollection, list[Json]]]) -> None:
            if generation != self.collection_generation:
                return
            for key in self.collection_rows.keys() - rows.keys():
                row, _, _ = self.collection_rows.pop(key)
                self.keys.pop(row.box, None)
                self.rows.remove(row)
                self.body.remove(row.box)
            for key, (collection, items) in rows.items():
                existing = self.collection_rows.get(key)
                if existing and existing[1:] == (collection, items):
                    continue
                row = existing[0] if existing else self.make_row(collection.name, self.body, key)
                heading = row.box.get_first_child()
                if isinstance(heading, Gtk.Label):
                    heading.set_label(collection.name)
                focused = next((button for button in row.buttons if button.has_focus()), None)
                row.clear()
                selected = None
                for meta in items:
                    button = self.poster(row, meta)
                    if isinstance(focused, PosterCard) and (
                            focused.meta["type"], focused.meta["id"]) == (meta["type"], meta["id"]):
                        selected = button
                row.message("" if items else "No available titles in this list.")
                see_all = SeeAllCard()
                see_all.connect("clicked", self.open_collection_clicked, collection)
                row.append(see_all)
                if isinstance(focused, SeeAllCard):
                    selected = see_all
                if focused is not None:
                    (selected or row.buttons[0]).grab_focus()
                self.collection_rows[key] = (row, collection, items)
            self.reorder_keyed_rows()
            self.focus_ready()

        self.submit(read, loaded, lambda _: None)

    def open_collection_clicked(self, _button: Gtk.Button, collection: MediaCollection) -> None:
        if self.open_collection is not None:
            self.open_collection(collection)

    def clear_custom_lists(self) -> None:
        self.custom_generation += 1
        for row in self.custom_rows:
            self.keys.pop(row.box, None)
            self.rows.remove(row)
            self.body.remove(row.box)
        self.custom_rows.clear()

    def load_custom_lists(self, addons: list[Addon]) -> None:
        client = self.trakt_client
        if client is None or not any(key.startswith(TRAKT_LIST_PREFIX)
                                     for key in self.layout.shown):
            return
        self.clear_custom_lists()
        generation = self.custom_generation
        status = self.make_row("Trakt custom lists", self.body)
        self.custom_rows.append(status)
        status.loading("Loading lists…")

        def loaded(names: list[tuple[str, str]]) -> None:
            if generation != self.custom_generation:
                return
            self.clear_custom_lists()
            for key, name in names:
                if self.layout.visible(key):
                    row = self.make_row(name, self.body, key)
                    self.custom_rows.append(row)
                    self.load_custom_page(client, addons, row, key)
            self.reorder_keyed_rows()
            self.focus_ready()

        def failed(error: str) -> None:
            if generation == self.custom_generation:
                self.retry(status, error, lambda: self.load_custom_lists(addons))

        self.submit(lambda: client.custom_lists(self.profile), loaded, failed)

    def load_custom_page(self, client: TraktClient, addons: list[Addon],
                         row: Row, key: str) -> None:
        generation = self.custom_generation
        lock = parental.current
        seen: set[tuple[str, str]] = set()
        page = 1
        busy = False
        more = Gtk.Button(label="Load more")

        def fetch(number: int) -> tuple[list[Json], bool]:
            metas, has_more = client.custom_list_items(self.profile, key, number)
            if not lock.kids:
                return metas, has_more
            enriched = []
            for meta in metas:
                try:
                    data = find_meta(self.client, addons, meta["type"], meta["id"])
                except AddonError:
                    data = {}
                enriched.append({**meta, **data})
            return enriched, has_more

        def load(_button: Gtk.Button | None = None) -> None:
            nonlocal busy
            if busy:
                return
            busy = True
            more.set_label("Loading…")
            row.loading("Loading titles…")
            self.submit(lambda: fetch(page), done, failed)

        def done(result: tuple[list[Json], bool]) -> None:
            nonlocal page, busy
            if generation != self.custom_generation:
                return
            busy = False
            page += 1
            metas, has_more = result
            focused = more.has_focus()
            if more in row.buttons:
                row.items.remove(more)
                row.buttons.remove(more)
            added = []
            for meta in metas:
                identity = (meta["type"], meta["id"])
                if identity in seen or not parental.visible(meta):
                    continue
                seen.add(identity)
                card = self.poster(row, meta)
                added.append(card)
                if not lock.kids:
                    self.hydrate_poster(addons, row, card, "")
            row.message("" if seen else ("No available titles on this page." if has_more
                                         else "No available movies or series in this list."))
            if has_more:
                more.set_label("Load more")
                row.append(more)
            if focused and (added or row.buttons):
                (added or row.buttons[-1:])[0].grab_focus()
            self.focus_ready()

        def failed(error: str) -> None:
            nonlocal busy
            if generation != self.custom_generation:
                return
            busy = False
            row.message(error)
            more.set_label("Retry")
            if more not in row.buttons:
                row.append(more)
            self.focus_ready()

        more.connect("clicked", load)
        load()

    def clear_private_trakt_rows(self) -> None:
        self.trakt_generation += 1
        self.clear_custom_lists()
        for key, row in self.discover_rows.items():
            if DISCOVER_ROWS[key][2]:
                row.clear()
                row.box.set_visible(False)

    def load_discover(self, addons: list[Addon], key: str) -> None:
        row, discover = self.discover_rows[key], self.discover
        if row.buttons or discover is None:
            return

        generation = self.trakt_generation

        def done(metas: list[Json]) -> None:
            if row.buttons or DISCOVER_ROWS[key][2] and generation != self.trakt_generation:
                return
            row.message("")
            visible = [meta for meta in metas if parental.visible(meta)]
            for meta in visible:
                self.hydrate_poster(addons, row, self.poster(row, meta), "")
            row.box.set_visible(bool(visible))
            self.focus_ready()

        self.submit(lambda: discover(key), done, lambda _error: row.box.set_visible(False))

    @staticmethod
    def addon_name(addon: Addon) -> str:
        manifest = stored_manifest(addon)
        return manifest["name"] if manifest else addon.url

    def load_manifest(self, addon: Addon, row: Row) -> None:
        row.clear()
        row.loading("Loading addon catalogs…")

        def fetch() -> Json:
            manifest = self.client.fetch_manifest(addon.url)
            self.profile.update_addon_manifest(addon, json.dumps(manifest))
            return manifest

        def loaded(manifest: Json) -> None:
            previous: Gtk.Widget = row.box
            catalogs = list(home_catalogs(manifest))
            if not catalogs:
                self.make_row(manifest["name"], self.body, after=previous).message(
                    "No browsable catalogs.")
            for catalog in catalogs:
                key = catalog_key(addon.url, catalog["type"], catalog["id"])
                if self.layout.visible(key):
                    previous = self.add_catalog(addon, catalog, manifest["name"], previous).box
            self.body.remove(row.box)
            self.rows.remove(row)
            self.focus_ready()

        self.submit(fetch, loaded, lambda error: self.retry(
            row, error, lambda: self.load_manifest(addon, row)))

    def add_catalog(self, addon: Addon, catalog: Json, addon_name: str,
                    after: Gtk.Widget | None) -> Row:
        row = self.make_row(row_title(catalog, addon_name), self.body,
                            catalog_key(addon.url, catalog["type"], catalog["id"]))
        self.body.reorder_child_after(row.box, after)
        row.box.set_size_request(-1, row_height())
        pending = Gtk.Button(label="Load catalog")
        pending.set_valign(Gtk.Align.START)
        row.append(pending)

        def start() -> None:
            if pending.get_label() == "Load catalog":
                self.load_catalog(row, addon, catalog)

        pending.connect("clicked", lambda _: start())
        self.scroll.when_visible(row.box, start)
        return row

    def load_catalog(self, row: Row, addon: Addon, catalog: Json, *,
                     refresh: bool = False) -> None:
        if not row.buttons:
            row.append(Gtk.Button(label="Loading catalog…"))
        waiting = row.buttons[0]
        row.box.set_size_request(-1, row_height())
        waiting.set_label("Loading catalog…")
        row.loading("")

        def replace() -> bool:
            focused = waiting.has_focus()
            row.clear()
            return focused

        def loaded(metas: list[Json]) -> None:
            items = ({**meta, "id": item_id, "type": catalog["type"]}
                     for meta in metas if (item_id := string(meta.get("id")))
                     and parental.visible(meta))
            first = next(items, None)
            if first is None:
                failed("This catalog is empty.")
                return
            focused = replace()
            row.message("")
            first_card = self.poster(row, first)
            if not self.hero.current:
                self.preview(first_card.meta, immediate=True)
            if focused:
                first_card.grab_focus()
            self.focus_ready()

            def add_batch() -> bool:
                if self.get_root() is None:
                    return GLib.SOURCE_REMOVE
                for _ in range(8):
                    meta = next(items, None)
                    if meta is None:
                        self.add_see_all(row, addon, catalog)
                        return GLib.SOURCE_REMOVE
                    self.poster(row, meta)
                return GLib.SOURCE_CONTINUE

            GLib.idle_add(add_batch)

        def failed(error: str) -> None:
            focused = replace()
            row.box.set_size_request(-1, -1)
            row.message(error)
            button = Gtk.Button(label="Retry")

            def retry(_button: Gtk.Button) -> None:
                button.disconnect(handler)
                self.load_catalog(row, addon, catalog, refresh=True)

            handler = button.connect("clicked", retry)
            row.append(button)
            if focused:
                button.grab_focus()
            self.focus_ready()

        self.submit(lambda: self.client.catalog(addon.url, catalog["type"], catalog["id"],
                                                refresh=refresh),
                    loaded, failed)

    def add_see_all(self, row: Row, addon: Addon, catalog: Json) -> None:
        if self.see_all is None:
            return
        card = SeeAllCard()
        card.connect("clicked", lambda _: self.see_all(addon, catalog))
        row.append(card)
        self.focus_ready()

    def review_row(self, addons: list[Addon], row: Row, entries: list[tuple[Json, object]],
                   render: Callable[[list[tuple[Json, object]], bool], None]) -> None:
        """Apply rating rules before displaying metadata sourced from watch state or trackers."""
        lock = parental.current
        key = id(row)
        ticket = self.review_tickets[key] = object()
        if not lock.kids or not entries:
            render(entries, False)
            return

        reviewed: list[tuple[Json, object]] = []

        def load(offset: int) -> None:
            batch = entries[offset:offset + 6]

            def job() -> list[tuple[Json, object]]:
                result = []
                for meta, extra in batch:
                    try:
                        found = find_meta(self.client, addons, meta["type"], meta["id"])
                    except AddonError:
                        found = {}
                    merged = {**meta, **found}
                    if not parental.rating(found) and parental.rating(meta):
                        merged["certification"] = parental.rating(meta)
                    if parental.allowed(merged, lock):
                        result.append((merged, extra))
                return result

            def done(result: list[tuple[Json, object]]) -> None:
                if self.review_tickets.get(key) is not ticket or parental.current != lock:
                    return
                reviewed.extend(result)
                if result or offset == 0:
                    render(reviewed, True)
                if offset + len(batch) < len(entries):
                    load(offset + len(batch))

            self.submit(job, done, lambda _error: done([]))

        load(0)

    def update_continue(self, addons: list[Addon], progress: list[Progress]) -> None:
        row = self.continue_row
        entries = [({"id": item.meta_id, "type": item.type}, item)
                   for item in continue_items(progress)] if self.layout.visible(CONTINUE) else []

        def render(items: list[tuple[Json, object]], reviewed: bool) -> None:
            selected = next(((card.meta["type"], card.meta["id"]) for card in row.buttons
                             if isinstance(card, PosterCard) and card.has_focus()), None)
            row.clear()
            row.message("")
            row.box.set_visible(bool(items) and self.layout.visible(CONTINUE))
            for meta, item in items:
                if not isinstance(item, Progress):
                    continue
                card = WideCard(meta, self.images, row.scroll, progress=item)
                card.connect("clicked", self.open_details)
                row.append(card)
                if not reviewed:
                    self.hydrate_poster(addons, row, card, "")
                if (item.type, item.meta_id) == selected:
                    card.grab_focus()
            self.focus_ready()

        self.review_row(addons, row, entries, render)

    def update_up_next(self, addons: list[Addon], progress: list[Progress]) -> None:
        """Next unwatched episode of series you finished an episode of; hidden when empty."""
        row = self.upnext_row
        candidates = up_next_candidates(progress) if self.layout.visible(UP_NEXT) else []
        if candidates == self.upnext_key:
            return
        self.upnext_key = candidates
        if not candidates:
            row.clear()
            row.box.set_visible(False)
            return
        watched: dict[str, set[str]] = {}
        for item in progress:
            if item.watched:
                watched.setdefault(item.meta_id, set()).add(item.video_id)
        client = self.client

        def job() -> list[tuple[Json, Json]]:
            found = []
            for meta_id, last in candidates:
                try:
                    meta = find_meta(client, addons, "series", meta_id)
                except Exception:
                    continue
                video = next_episode(meta, last, watched.get(meta_id, set()))
                if video is not None:
                    found.append((meta, video))
            return found

        def done(found: list[tuple[Json, Json]]) -> None:
            if self.upnext_key is not candidates:
                return
            row.clear()
            row.message("")
            for meta, video in found:
                if not parental.visible(meta):
                    continue
                card = WideCard(meta, self.images, row.scroll, progress=Progress(
                    "series", meta["id"], video["id"], 0, 0, False, ""))
                card.connect("clicked", self.open_details)
                row.append(card)
            row.box.set_visible(bool(row.buttons))
            self.focus_ready()

        self.submit(job, done, lambda _: None)

    def update_upcoming(self, addons: list[Addon], progress: list[Progress]) -> None:
        """Episodes of series you watch airing in the next two weeks; hidden when empty."""
        row = self.upcoming_row
        series = followed_series(progress) if self.layout.visible(UPCOMING) else []
        if series == self.upcoming_key:
            return
        self.upcoming_key = series
        if not series:
            row.clear()
            row.box.set_visible(False)
            return
        client = self.client
        today = datetime.now().date().isoformat()

        def job() -> list[tuple[str, Json, Json]]:
            found = []
            for meta_id in series:
                try:
                    meta = find_meta(client, addons, "series", meta_id)
                except Exception:
                    continue
                found += [(date, meta, video) for date, video in upcoming_episodes(meta, today)]
            return sorted(found, key=lambda entry: entry[0])[:30]

        def done(found: list[tuple[str, Json, Json]]) -> None:
            if self.upcoming_key is not series:
                return
            row.clear()
            row.message("")
            for date, meta, video in found:
                if not parental.visible(meta):
                    continue
                card = WideCard(meta, self.images, row.scroll, progress=Progress(
                    "series", meta["id"], video["id"], 0, 0, False, ""),
                    note=air_label(date, today))
                card.connect("clicked", self.open_details)
                row.append(card)
            row.box.set_visible(bool(row.buttons))
            self.focus_ready()

        self.submit(job, done, lambda _: None)

    def update_recent(self, addons: list[Addon], progress: list[Progress]) -> None:
        row = self.recent_row
        keys = recently_watched(progress) if self.layout.visible(RECENT) else []
        if [(card.meta["type"], card.meta["id"]) for card in row.buttons
                if isinstance(card, PosterCard)] == keys:
            return
        entries = [({"id": meta_id, "type": type_}, None) for type_, meta_id in keys]

        def render(items: list[tuple[Json, object]], reviewed: bool) -> None:
            row.clear()
            row.message("")
            row.box.set_visible(bool(items) and self.layout.visible(RECENT))
            for meta, _ in items:
                card = self.poster(row, meta)
                if not reviewed:
                    self.hydrate_poster(addons, row, card, "")
            self.focus_ready()

        self.review_row(addons, row, entries, render)

    def update_watchlist(self, addons: list[Addon], watchlist: list[Json]) -> None:
        row = self.watchlist_row
        if self.watchlist == watchlist:
            return
        self.watchlist = watchlist

        def render(items: list[tuple[Json, object]], reviewed: bool) -> None:
            selected = next((button.meta["id"] for button in row.buttons
                             if isinstance(button, PosterCard) and button.has_focus()), None)
            row.clear()
            for meta, _ in items:
                if not parental.visible(meta):
                    continue
                card = self.poster(row, meta)
                if not reviewed:
                    self.hydrate_poster(addons, row, card, "")
                if meta["id"] == selected:
                    card.grab_focus()
            if self.watchlist_retry is not None:
                row.append(self.watchlist_retry)
            self.render_watchlist_status()
            self.focus_ready()

        self.review_row(addons, row, [(meta, None) for meta in watchlist], render)

    def set_watchlist_status(self, message: str, retry: Callable[[], None] | None = None) -> None:
        row = self.watchlist_row
        if self.watchlist_retry is not None:
            row.items.remove(self.watchlist_retry)
            row.buttons.remove(self.watchlist_retry)
            self.watchlist_retry = None
        if retry is not None:
            button = Gtk.Button(label="Retry")
            button.connect("clicked", lambda _: retry())
            row.append(button)
            self.watchlist_retry = button
        self.watchlist_status = message
        self.render_watchlist_status()
        self.focus_ready()

    def render_watchlist_status(self) -> None:
        if self.watchlist_status == "Syncing Trakt…" or (
                self.watchlist is None and not self.watchlist_status):
            self.watchlist_row.loading(self.watchlist_status or "Loading watchlist…")
        else:
            self.watchlist_row.message(self.watchlist_status or (
                "" if any(isinstance(button, PosterCard) for button in self.watchlist_row.buttons)
                else "No watchlist titles."))

    def hydrate_poster(self, addons: list[Addon], row: Row, card: PosterCard,
                       subtitle: str) -> None:
        type_, item_id = card.meta["type"], card.meta["id"]

        def loaded(meta: Json) -> None:
            if card not in row.buttons:
                return
            if not parental.visible({**card.meta, **meta}):
                row.items.remove(card)
                row.buttons.remove(card)
                self.focus_ready()
                return
            card.update(meta, subtitle, self.images, row.scroll)
            if card.has_focus() and card in row.buttons:
                self.preview(card.meta, immediate=True)

        row.scroll.when_visible(card, lambda: self.submit(
            lambda: find_meta(self.client, addons, type_, item_id), loaded, lambda _: None))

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
