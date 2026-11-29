"""Profile-scoped library grid with local filtering and sorting."""
from __future__ import annotations

import json
from collections.abc import Callable

from gi.repository import Gtk

from ..addons import Json
from ..db import LibraryItem, ProfileData
from ..images import ImageLoader
from .common import Job, PosterCard, ScrollBody, label, skeleton, title

COLUMNS = 4


class LibraryView(Gtk.Box):
    def __init__(self, profile: ProfileData, images: ImageLoader, submit: Job,
                 open_details: Callable[[PosterCard], None], focus_ready: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.profile, self.images, self.submit = profile, images, submit
        self.open_details, self.focus_ready = open_details, focus_ready
        self.items: list[Json] = []
        self.cards: list[PosterCard] = []
        self.filter = ""
        self.sort_title = False
        self.dirty = True
        self.generation = 0
        self.append(label("Library", "section-title"))
        bar = Gtk.Box(spacing=8)
        self.append(bar)
        self.controls: list[Gtk.Button] = []
        for name, type_ in (("All", ""), ("Movies", "movie"), ("Series", "series")):
            button = Gtk.Button(label=name)
            button.connect("clicked", self.apply_filter, type_)
            self.controls.append(button)
            bar.append(button)
        self.controls[0].add_css_class("suggested-action")
        self.sort = Gtk.Button(label="Sort: Recently added")
        self.sort.connect("clicked", self.toggle_sort)
        self.controls.append(self.sort)
        self.retry = Gtk.Button(label="Retry", visible=False)
        self.retry.connect("clicked", lambda _: self.load())
        bar.append(self.sort)
        bar.append(self.retry)
        self.status = label("Loading Library…")
        self.append(self.status)
        self.placeholder = skeleton(posters=True)
        self.append(self.placeholder)
        self.grid = Gtk.Grid(column_spacing=12, row_spacing=12, halign=Gtk.Align.START,
                             valign=Gtk.Align.START, margin_top=5, margin_start=5)
        self.scroll = ScrollBody(self.grid)
        self.append(self.scroll)

    def focus_rows(self) -> list[list[Gtk.Button]]:
        controls = self.controls + ([self.retry] if self.retry.get_visible() else [])
        return [controls, *(self.cards[i:i + COLUMNS] for i in range(0, len(self.cards), COLUMNS))]

    def apply_filter(self, selected: Gtk.Button, type_: str) -> None:
        self.filter = type_
        for button in self.controls[:3]:
            button.remove_css_class("suggested-action")
        selected.add_css_class("suggested-action")
        self.render()

    def toggle_sort(self, button: Gtk.Button) -> None:
        self.sort_title = not self.sort_title
        button.set_label("Sort: Title" if self.sort_title else "Sort: Recently added")
        self.render()

    def load(self) -> None:
        if not self.dirty:
            return
        self.dirty = False
        self.generation += 1
        generation = self.generation
        self.retry.set_visible(False)
        self.status.set_visible(True)
        self.status.set_label("Loading Library…")
        self.placeholder.set_visible(not self.cards)
        self.focus_ready()

        def read() -> list[Json]:
            return [self.metadata(item) for item in self.profile.list_library()]

        def loaded(items: list[Json]) -> None:
            if generation == self.generation:
                self.items = items
                self.render()

        def failed(error: str) -> None:
            if generation == self.generation:
                self.placeholder.set_visible(False)
                self.status.set_label(error)
                self.retry.set_visible(True)
                self.dirty = True
                self.focus_ready()

        self.submit(read, loaded, failed)

    @staticmethod
    def metadata(item: LibraryItem) -> Json:
        try:
            data = json.loads(item.meta_json)
        except ValueError:
            data = {}
        return {**(data if isinstance(data, dict) else {}), "id": item.meta_id, "type": item.type}

    def render(self) -> None:
        items = [item for item in self.items if not self.filter or item["type"] == self.filter]
        if self.sort_title:
            items.sort(key=lambda item: title(item).casefold())
        if items != [card.meta for card in self.cards]:
            root = self.get_root()
            focus = root.get_focus() if isinstance(root, Gtk.Window) else None
            index = self.cards.index(focus) if focus in self.cards else None
            for card in self.cards:
                self.grid.remove(card)
            self.cards.clear()
            for offset, meta in enumerate(items):
                card = PosterCard(meta, self.images, self.scroll)
                card.connect("clicked", self.open_details)
                self.grid.attach(card, offset % COLUMNS, offset // COLUMNS, 1, 1)
                self.cards.append(card)
            if index is not None and self.cards:
                self.cards[min(index, len(self.cards) - 1)].grab_focus()
        self.placeholder.set_visible(False)
        self.status.set_label("" if items else "No saved titles match this filter." if self.filter
                              else "Your Library is empty.")
        self.status.set_visible(not items)
        self.focus_ready()
