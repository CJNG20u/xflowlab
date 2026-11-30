"""Profile-scoped library grid with local filtering and sorting."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

from .. import parental
from ..addons import Json
from ..db import MediaCollection, ProfileData
from ..library_logic import (
    FILTERS, SETTING, SORTS, WatchState, collection_view_key, completion, library_meta,
    load_view, matches, sort_items, watch_states,
)
from ..trakt import list_progress
from ..images import ImageLoader
from .common import Job, PosterCard, ScrollBody, label, skeleton

COLUMNS = 4


class LibraryView(Gtk.Box):
    def __init__(self, profile: ProfileData, images: ImageLoader, submit: Job,
                 open_details: Callable[[PosterCard], None], focus_ready: Callable[[], None],
                 choose_list: Callable[[Gtk.Button], None],
                 manage_collection: Callable[[Gtk.Button, MediaCollection], None],
                 collection_sort_changed: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.profile, self.images, self.submit = profile, images, submit
        self.open_details, self.focus_ready = open_details, focus_ready
        self.collection_sort_changed = collection_sort_changed
        self.collection: MediaCollection | None = None
        self.items: list[Json] = []
        self.cards: list[PosterCard] = []
        self.filter = "All"
        self.sort_name = SORTS[0]
        self.states: dict[tuple[str, str], WatchState] = {}
        self.dirty = True
        self.ready = False
        self.generation = 0
        header = Gtk.Box(spacing=8)
        self.heading = label("Library", "section-title")
        header.append(self.heading)
        self.lists = Gtk.Button(label="Lists…", css_classes=["pill"])
        self.lists.connect("clicked", choose_list)
        header.append(self.lists)
        self.manage = Gtk.Button(label="Manage collection", css_classes=["pill"], visible=False)

        def manage_current(button: Gtk.Button) -> None:
            if self.collection is not None:
                manage_collection(button, self.collection)

        self.manage.connect("clicked", manage_current)
        header.append(self.manage)
        self.append(header)
        bar = Gtk.Box(spacing=8)
        self.append(bar)
        self.controls: list[Gtk.Button] = []
        self.filter_buttons: dict[str, Gtk.Button] = {}
        for name in FILTERS:
            button = Gtk.Button(label=name, css_classes=["pill"])
            button.connect("clicked", self.apply_filter, name)
            self.controls.append(button)
            self.filter_buttons[name] = button
            bar.append(button)
        self.filter_buttons["All"].add_css_class("suggested-action")
        self.sort = Gtk.Button(label=f"Sort: {SORTS[0]}", css_classes=["pill"])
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
        controls = (self.controls if self.ready else []) + ([self.retry] if self.retry.get_visible() else [])
        return [[self.lists, *([self.manage] if self.manage.get_visible() else [])],
                *([controls] if controls else []),
                *(self.cards[i:i + COLUMNS] for i in range(0, len(self.cards), COLUMNS))]

    def apply_filter(self, _selected: Gtk.Button | None, name: str, *, save: bool = True) -> None:
        self.filter = name
        for key, button in self.filter_buttons.items():
            if key == name:
                button.add_css_class("suggested-action")
            else:
                button.remove_css_class("suggested-action")
        if save:
            self.save_view()
        self.render()

    def toggle_sort(self, button: Gtk.Button) -> None:
        self.sort_name = SORTS[(SORTS.index(self.sort_name) + 1) % len(SORTS)]
        button.set_label(f"Sort: {self.sort_name}")
        self.save_view(sort_changed=True)
        self.render()

    def select_collection(self, collection: MediaCollection | None) -> None:
        if self.collection == collection:
            return
        self.collection = collection
        self.heading.set_label(collection.name if collection else "Library")
        self.manage.set_visible(collection is not None and not collection.favorite)
        for card in self.cards:
            self.grid.remove(card)
        self.cards.clear()
        self.items.clear()
        self.dirty = True
        self.load()

    def view_key(self) -> str:
        return SETTING if self.collection is None else collection_view_key(self.collection.id)

    def save_view(self, *, sort_changed: bool = False) -> None:
        view = {"filter": self.filter, "sort": self.sort_name}
        key = self.view_key()
        refresh = sort_changed and self.collection is not None
        self.submit(lambda: self.profile.set_setting(key, view),
                    lambda _: self.collection_sort_changed() if refresh else None,
                    lambda _: None)

    def load(self) -> None:
        if not self.dirty:
            return
        self.dirty = False
        self.generation += 1
        generation = self.generation
        self.retry.set_visible(False)
        self.ready = False
        for button in self.controls:
            button.set_sensitive(False)
        self.status.set_visible(True)
        self.status.set_label("Loading Library…")
        self.placeholder.set_visible(not self.cards)
        self.focus_ready()

        collection, key = self.collection, self.view_key()

        def read() -> tuple[list[Json], dict, tuple[str, str]]:
            items = (self.profile.list_library() if collection is None
                     else self.profile.list_collection_items(collection.id))
            return ([library_meta(item) for item in items], watch_states(list_progress(self.profile)),
                    load_view(self.profile.get_setting(key)))

        def loaded(result: tuple[list[Json], dict, tuple[str, str]]) -> None:
            if generation == self.generation:
                self.ready = True
                for button in self.controls:
                    button.set_sensitive(True)
                self.items, self.states, (chosen, order) = result
                self.sort_name = order
                self.sort.set_label(f"Sort: {order}")
                self.apply_filter(None, chosen, save=False)

        def failed(error: str) -> None:
            if generation == self.generation:
                self.placeholder.set_visible(False)
                self.status.set_label(error)
                self.retry.set_visible(True)
                self.dirty = True
                self.focus_ready()

        self.submit(read, loaded, failed)

    def render(self) -> None:
        items = sort_items([item for item in self.items if parental.visible(item) and matches(
            item, self.states.get((item["type"], item["id"])), self.filter)],
            self.sort_name, self.states)
        if items != [card.meta for card in self.cards]:
            root = self.get_root()
            focus = root.get_focus() if isinstance(root, Gtk.Window) else None
            index = self.cards.index(focus) if focus in self.cards else None
            focused = (focus.meta["type"], focus.meta["id"]) if index is not None else None
            for card in self.cards:
                self.grid.remove(card)
            self.cards.clear()
            for offset, meta in enumerate(items):
                done = completion(meta, self.states.get((meta["type"], meta["id"])))
                subtitle = f"{done[0]} of {done[1]} episodes" if done and done[0] else ""
                card = PosterCard(meta, self.images, self.scroll, subtitle=subtitle)
                card.connect("clicked", self.open_details)
                self.grid.attach(card, offset % COLUMNS, offset // COLUMNS, 1, 1)
                self.cards.append(card)
            if index is not None and self.cards:
                card = next((card for card in self.cards
                             if (card.meta["type"], card.meta["id"]) == focused),
                            self.cards[min(index, len(self.cards) - 1)])
                card.grab_focus()
        self.placeholder.set_visible(False)
        empty = "Your Library is empty." if self.collection is None else "This list is empty."
        self.status.set_label("" if items else "No saved titles match this filter."
                              if self.filter != "All" else empty)
        self.status.set_visible(not items)
        self.focus_ready()
