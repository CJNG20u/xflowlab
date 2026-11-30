"""Remote keyboard and incremental catalog results."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import replace
from string import ascii_uppercase, digits
from threading import Event

from gi.repository import GLib, Gtk

from ..addons import AddonClient, AddonError, Json, SearchSource
from ..browse_filters import HISTORY, SEARCH_FILTERS, BrowseFilters, history, remember_query, suggestions
from ..db import ProfileData
from ..images import ImageLoader
from .. import parental
from .common import Job, PosterCard, ScrollBody, label, make_row, string


class SearchView(Gtk.Box):
    def __init__(self, profile: ProfileData, client: AddonClient, images: ImageLoader,
                 submit: Job, open_details: Callable[[PosterCard], None],
                 focus_ready: Callable[[], None],
                 edit_filters: Callable[[Gtk.Button, SearchView], None],
                 confirm_clear_history: Callable[[Gtk.Button, Callable[[], None]], None], *,
                 save: Job | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.append(label("Search", "section-title"))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.append(ScrollBody(body))
        self.entry = Gtk.Entry(placeholder_text="Search movies and series", max_length=120)
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], ["Search movies and series"])
        bar = Gtk.Box(spacing=8)
        self.entry.set_hexpand(True)
        bar.append(self.entry)
        search = Gtk.Button(label="Search", css_classes=["pill"])
        search.connect("clicked", lambda _: self.submit_query())
        bar.append(search)
        filter_button = Gtk.Button(label="Filters…", css_classes=["pill"])
        filter_button.connect("clicked", lambda button: edit_filters(button, self))
        bar.append(filter_button)
        body.append(bar)
        self.keyboard: list[list[Gtk.Widget]] = [[self.entry, search, filter_button]]
        keys = ascii_uppercase + digits
        for offset in range(0, len(keys), 9):
            bar = Gtk.Box(spacing=8, homogeneous=True)
            body.append(bar)
            self.keyboard.append([self.key(bar, char, char) for char in keys[offset:offset + 9]])
        bar = Gtk.Box(spacing=8, homogeneous=True)
        body.append(bar)
        self.keyboard.append([self.key(bar, "Space", " "), self.key(bar, "Delete", ""),
                              self.key(bar, "Clear", None)])
        self.history_box = Gtk.Box(spacing=8)
        body.append(ScrollBody(self.history_box, horizontal=True))
        self.history_buttons: list[Gtk.Button] = []
        self.clear_history_button = Gtk.Button(label="Clear history", css_classes=["pill"])
        self.clear_history_button.connect("clicked", lambda button: confirm_clear_history(
            button, self.clear_history))
        status = Gtk.Box(spacing=12)
        body.append(status)
        self.status = label("Enter a title to search.")
        status.append(self.status)
        self.retry = Gtk.Button(label="Retry", visible=False)
        status.append(self.retry)
        self.results = {type_: make_row(name, body)
                        for type_, name in (("movie", "Movies"), ("series", "Series"))}
        for row in self.results.values():
            row.box.set_visible(False)
        self.more = Gtk.Button(label="Load more", visible=False, halign=Gtk.Align.START)
        self.more.connect("clicked", lambda _: self.start(append=True))
        body.append(self.more)
        self.profile, self.client, self.images = profile, client, images
        self.submit, self.open_details, self.focus_ready = submit, open_details, focus_ready
        self.save = save or submit
        self.timer = 0
        self.cancelled = Event()
        self.query = ""
        self.filters = BrowseFilters()
        self.queries: list[str] = []
        self.settings_loaded = False
        self.settings_changed = False
        self.history_changed = False
        self.searching = False
        self.append_failed = False
        self.cursors: dict[tuple[int, int], SearchSource] = {}
        self.retry_cursors: list[SearchSource] = []
        self.seen: dict[tuple[int, int], set[str]] = {}
        self.failed = 0
        self.completed = 0
        self.positions: dict[str, list[tuple[int, int]]] = {}
        self.entry.connect("changed", self.changed)
        self.entry.connect("activate", lambda _: self.submit_query())
        self.retry.connect("clicked", lambda _: self.start(refresh=True, append=self.append_failed))

    def key(self, bar: Gtk.Box, name: str, value: str | None) -> Gtk.Button:
        button = Gtk.Button(label=name)
        button.connect("clicked", lambda _: self.edit(value))
        bar.append(button)
        return button

    def edit(self, value: str | None) -> None:
        current = self.entry.get_text()
        self.entry.set_text("" if value is None else current + value if value else current[:-1])
        self.entry.set_position(-1)

    def focus_rows(self) -> list[list[Gtk.Widget]]:
        retry = [[self.retry]] if self.retry.get_visible() else []
        history_row = [self.history_buttons] if self.history_buttons else []
        more = [[self.more]] if self.more.get_visible() else []
        return [*self.keyboard, *history_row, *retry,
                *(row.buttons for row in self.results.values() if row.buttons), *more]

    def load_settings(self) -> None:
        if self.settings_loaded:
            return
        self.settings_loaded = True

        def loaded(result: tuple[object, object]) -> None:
            stored, filters = result
            if not self.settings_changed:
                self.filters = BrowseFilters.load(filters)
            if not self.history_changed:
                self.queries = history(stored)
                self.render_history()
            if self.query and not self.settings_changed:
                self.start()

        self.submit(lambda: (self.profile.get_setting(HISTORY),
                             self.profile.get_setting(SEARCH_FILTERS)), loaded, lambda _: None)

    def set_filters(self, filters: BrowseFilters) -> None:
        self.settings_changed = True
        self.filters = filters
        self.save(lambda: self.profile.set_setting(SEARCH_FILTERS, filters.dump()),
                    lambda _: None, lambda _: None)
        if self.query:
            self.start()

    def clear_filters(self) -> None:
        self.set_filters(BrowseFilters())

    def submit_query(self) -> None:
        if not self.query:
            return
        self.remember()
        self.start()

    def remember(self) -> None:
        self.write_history(remember_query(self.queries, self.query))

    def clear_history(self) -> None:
        self.write_history([])

    def write_history(self, queries: list[str]) -> None:
        self.history_changed = True
        self.queries = queries
        self.render_history()
        self.save(lambda: self.profile.set_setting(HISTORY, queries), lambda _: None,
                    lambda _: None)

    def render_history(self) -> None:
        for button in self.history_buttons:
            self.history_box.remove(button)
        self.history_buttons.clear()
        if not self.queries:
            self.focus_ready()
            return
        for query in suggestions(self.queries, self.query):
            button = Gtk.Button(label=query, css_classes=["pill"])
            button.connect("clicked", lambda _, query=query: self.select_suggestion(query))
            self.history_box.append(button)
            self.history_buttons.append(button)
        self.history_box.append(self.clear_history_button)
        self.history_buttons.append(self.clear_history_button)
        self.focus_ready()

    def select_suggestion(self, query: str) -> None:
        self.entry.set_text(query)
        self.entry.set_position(-1)
        self.submit_query()

    def result_activated(self, card: PosterCard) -> None:
        self.remember()
        self.open_details(card)

    def cancel(self) -> None:
        self.cancelled.set()
        self.searching = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def changed(self, entry: Gtk.Entry) -> None:
        query = entry.get_text().strip()
        if query == self.query and not self.timer:
            return
        self.cancel()
        self.query = query
        self.render_history()
        self.reset()
        if query:
            def delayed() -> bool:
                self.timer = 0
                return self.start()

            self.timer = GLib.timeout_add(400, delayed)

    def reset(self) -> None:
        self.retry.set_visible(False)
        self.more.set_visible(False)
        self.cursors.clear()
        self.retry_cursors.clear()
        self.seen.clear()
        self.append_failed = False
        self.failed = 0
        self.completed = 0
        self.positions = {type_: [] for type_ in self.results}
        for row in self.results.values():
            row.clear()
            row.box.set_visible(bool(self.query))
            if self.query:
                row.loading("")
            else:
                row.message("")
        self.status.set_label("Searching…" if self.query else "Enter a title to search.")
        self.focus_ready()

    def start(self, *, refresh: bool = False, append: bool = False) -> bool:
        if not self.query or append and self.searching:
            return GLib.SOURCE_REMOVE
        self.cancel()
        if not append:
            self.reset()
        else:
            self.failed = self.completed = 0
            self.retry.set_visible(False)
            self.more.set_label("Loading…")
            self.status.set_label("Loading more results…")
        self.searching = True
        cancelled = self.cancelled = Event()
        query, filters = self.query, self.filters
        sources = tuple(self.retry_cursors if refresh else self.cursors.values()) if append else None
        self.retry_cursors.clear()
        first_new = None
        pending: deque[Iterator[None]] = deque()
        fetching = True
        error_message = ""

        def query_addons() -> None:
            if not cancelled.is_set():
                for source, data in self.client.search_pages(
                        self.profile.list_addons() if sources is None else (), query, cancelled,
                        sources=sources, type_=filters.type_, refresh=refresh):
                    GLib.idle_add(receive, source, data)

        def receive(source: SearchSource, data: list[Json] | AddonError) -> bool:
            if cancelled.is_set():
                return GLib.SOURCE_REMOVE
            if isinstance(data, AddonError):
                self.failed += 1
                if append:
                    self.retry_cursors.append(source)
                return GLib.SOURCE_REMOVE
            self.completed += 1
            if source.type in self.results:
                pending.append(render_result(source, data))
                if len(pending) == 1:
                    GLib.idle_add(render_batch)
            return GLib.SOURCE_REMOVE

        def render_result(source: SearchSource, data: list[Json]) -> Iterator[None]:
            nonlocal first_new
            position, type_ = source.position, source.type
            row = self.results[type_]
            positions = self.positions[type_]
            seen = self.seen.setdefault(position, set())
            advances = False
            index = next((i for i, key in enumerate(positions) if key > position), len(positions))
            for meta in data:
                item_id = string(meta.get("id"))
                if not item_id or item_id in seen:
                    yield
                    continue
                seen.add(item_id)
                advances = True
                if parental.visible(meta) and filters.matches(meta, type_):
                    card = PosterCard({**meta, "id": item_id, "type": type_}, self.images,
                                      row.scroll, subtitle=source.name)
                    card.connect("clicked", self.result_activated)
                    first_new = first_new or card
                    previous = row.buttons[index - 1] if index else None
                    row.items.insert_child_after(card, previous)
                    row.buttons.insert(index, card)
                    positions.insert(index, position)
                    index += 1
                    row.message("")
                yield
            if source.paged and advances:
                self.cursors[position] = replace(source, skip=source.skip + len(data))
            else:
                self.cursors.pop(position, None)

        def render_batch() -> bool:
            if cancelled.is_set():
                return GLib.SOURCE_REMOVE
            for _ in range(8):
                if not pending:
                    if not fetching:
                        render_status(error_message)
                    return GLib.SOURCE_REMOVE
                if next(pending[0], False) is False:
                    pending.popleft()
            return GLib.SOURCE_CONTINUE

        def finish(error: str = "") -> None:
            nonlocal fetching, error_message
            fetching = False
            error_message = error
            if not cancelled.is_set() and not pending:
                render_status(error)

        def render_status(error: str) -> None:
            self.searching = False
            self.append_failed = append and bool(error or self.failed)
            if self.failed and not error:
                error = ("Some catalogs could not load the next page." if append
                         else "Some catalogs could not be searched." if self.completed
                         else "Could not search the addon catalogs.")
            for row in self.results.values():
                row.message("No matches in fetched pages."
                            if not row.buttons and (self.completed or not error) else "")
                row.box.set_visible(not filters.type_ or self.results[filters.type_] is row)
            self.status.set_label(error)
            focused = self.more.has_focus()
            self.more.set_label("Load more")
            self.more.set_visible(bool(self.cursors))
            self.retry.set_visible(bool(error))
            if focused and append and first_new is not None:
                first_new.grab_focus()
            elif focused and self.retry.get_visible():
                self.retry.grab_focus()
            self.focus_ready()

        self.submit(query_addons, lambda _: finish(), finish)
        return GLib.SOURCE_REMOVE
