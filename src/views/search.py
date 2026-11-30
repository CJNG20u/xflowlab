"""Remote keyboard and incremental catalog results."""
from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from string import ascii_uppercase, digits
from threading import Event

from gi.repository import GLib, Gtk

from ..addons import AddonClient, AddonError, Json
from ..db import ProfileData
from ..images import ImageLoader
from .. import parental
from .common import Job, PosterCard, ScrollBody, label, make_row, string


class SearchView(Gtk.Box):
    def __init__(self, profile: ProfileData, client: AddonClient, images: ImageLoader,
                 submit: Job, open_details: Callable[[PosterCard], None],
                 focus_ready: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.append(label("Search", "section-title"))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.append(ScrollBody(body))
        self.entry = Gtk.Entry(placeholder_text="Search movies and series")
        self.entry.update_property([Gtk.AccessibleProperty.LABEL], ["Search movies and series"])
        body.append(self.entry)
        self.keyboard: list[list[Gtk.Widget]] = [[self.entry]]
        keys = ascii_uppercase + digits
        for offset in range(0, len(keys), 9):
            bar = Gtk.Box(spacing=8, homogeneous=True)
            body.append(bar)
            self.keyboard.append([self.key(bar, char, char) for char in keys[offset:offset + 9]])
        bar = Gtk.Box(spacing=8, homogeneous=True)
        body.append(bar)
        self.keyboard.append([self.key(bar, "Space", " "), self.key(bar, "Delete", ""),
                              self.key(bar, "Clear", None)])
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
        self.profile, self.client, self.images = profile, client, images
        self.submit, self.open_details, self.focus_ready = submit, open_details, focus_ready
        self.timer = 0
        self.cancelled = Event()
        self.query = ""
        self.failed = 0
        self.completed = 0
        self.positions: dict[str, list[tuple[int, int]]] = {}
        self.entry.connect("changed", self.changed)
        self.retry.connect("clicked", lambda _: self.start(refresh=True))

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
        return [*self.keyboard, *retry, *(row.buttons for row in self.results.values() if row.buttons)]

    def cancel(self) -> None:
        self.cancelled.set()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def changed(self, entry: Gtk.Entry) -> None:
        query = entry.get_text().strip()
        if query == self.query and not self.timer:
            return
        self.cancel()
        self.query = query
        self.reset()
        if query:
            self.timer = GLib.timeout_add(400, self.start)

    def reset(self) -> None:
        self.retry.set_visible(False)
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

    def start(self, *, refresh: bool = False) -> bool:
        self.timer = 0
        self.reset()
        cancelled = self.cancelled = Event()
        query = self.query
        pending: deque[Iterator[None]] = deque()
        fetching = True
        error_message = ""

        def query_addons() -> None:
            if not cancelled.is_set():
                for result in self.client.search(self.profile.list_addons(), query, cancelled,
                                                 refresh=refresh):
                    GLib.idle_add(receive, *result)

        def receive(position: tuple[int, int], type_: str, name: str,
                    data: list[Json] | AddonError) -> bool:
            if cancelled.is_set():
                return GLib.SOURCE_REMOVE
            if isinstance(data, AddonError):
                self.failed += 1
            else:
                self.completed += 1
            if isinstance(data, list) and type_ in self.results:
                pending.append(render_result(position, type_, name, data))
                if len(pending) == 1:
                    GLib.idle_add(render_batch)
            return GLib.SOURCE_REMOVE

        def render_result(position: tuple[int, int], type_: str, name: str,
                          data: list[Json]) -> Iterator[None]:
            row = self.results[type_]
            positions = self.positions[type_]
            index = next((i for i, key in enumerate(positions) if key > position), len(positions))
            for meta in data:
                if (item_id := string(meta.get("id"))) and parental.visible(meta):
                    card = PosterCard({**meta, "id": item_id, "type": type_}, self.images,
                                      row.scroll, subtitle=name)
                    card.connect("clicked", self.open_details)
                    previous = row.buttons[index - 1] if index else None
                    row.items.insert_child_after(card, previous)
                    row.buttons.insert(index, card)
                    positions.insert(index, position)
                    index += 1
                    row.message("")
                yield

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
            if self.failed and not error:
                error = ("Some catalogs could not be searched." if self.completed
                         else "Could not search the addon catalogs.")
            for row in self.results.values():
                row.message("No results." if not row.buttons and (self.completed or not error) else "")
            self.status.set_label(error)
            self.retry.set_visible(bool(error) or not any(row.buttons for row in self.results.values()))
            self.focus_ready()

        self.submit(query_addons, lambda _: finish(), finish)
        return GLib.SOURCE_REMOVE
