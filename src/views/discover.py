"""Browse any addon catalog with type, catalog and genre pills and a paged grid."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from gi.repository import Gtk

from ..addons import AddonClient, Json, stored_manifest
from ..browse_filters import BrowseFilters
from ..db import Addon, ProfileData
from ..images import ImageLoader
from .. import parental
from .common import Job, PosterCard, ScrollBody, label, skeleton, string

COLUMNS = 6
TYPES = (("All", ""), ("Movies", "movie"), ("Series", "series"))


@dataclass(frozen=True)
class Source:
    addon: Addon
    addon_name: str
    catalog: Json

    @property
    def name(self) -> str:
        return string(self.catalog.get("name")) or self.catalog["id"]

    @property
    def type(self) -> str:
        return self.catalog["type"]

    def extra(self, name: str) -> Json | None:
        return next((extra for extra in self.catalog.get("extra", [])
                     if extra.get("name") == name), None)

    def supports(self, name: str) -> bool:
        return self.extra(name) is not None or name in self.catalog.get("extraSupported", [])

    def required(self) -> set[str]:
        required = set(self.catalog.get("extraRequired", []))
        return required | {extra["name"] for extra in self.catalog.get("extra", [])
                           if extra.get("isRequired")}

    def options(self, name: str) -> list[str]:
        options = (self.extra(name) or {}).get("options", [])
        return [option for option in options if isinstance(option, str) and option.strip()]

    def genres(self) -> list[str]:
        return self.options("genre")


def discover_sources(addons: list[Addon]) -> list[Source]:
    """Catalogs you can browse with optional genre or sort controls."""
    sources = []
    for addon in addons:
        manifest = stored_manifest(addon) if addon.enabled else None
        if manifest is None:
            continue
        for catalog in manifest["catalogs"]:
            source = Source(addon, manifest["name"], catalog)
            if source.required() <= {"genre", "sort"} and all(
                    source.options(name) for name in source.required()):
                sources.append(source)
    return sources


def page_extras(source: Source, genre: str, skip: int, sort: str = "") -> dict[str, str | int]:
    extras: dict[str, str | int] = {}
    if genre or "genre" in source.required():
        extras["genre"] = genre or source.genres()[0]
    if sort in source.options("sort"):
        extras["sort"] = sort
    elif "sort" in source.required():
        extras["sort"] = source.options("sort")[0]
    if skip and source.supports("skip"):
        extras["skip"] = skip
    return extras


VIEW_SETTING = "discover_view"  # last type, catalog and genre


class DiscoverView(Gtk.Box):
    def __init__(self, profile: ProfileData, client: AddonClient, images: ImageLoader,
                 submit: Job, open_details: Callable[[PosterCard], None],
                 focus_ready: Callable[[], None],
                 edit_filters: Callable[[Gtk.Button, DiscoverView], None], *, save: Job | None = None) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.profile, self.client, self.images = profile, client, images
        self.submit, self.open_details, self.focus_ready = submit, open_details, focus_ready
        self.save = save or submit
        self.sources: list[Source] = []
        self.type = ""
        self.source: Source | None = None
        self.genre = ""
        self.filters = BrowseFilters()
        self.provider_sort = ""
        self.wanted_sort = ""
        self.raw_ids: set[str] = set()
        self.page_loading = False
        self.source_error = False
        self.skip = 0
        self.generation = 0
        self.loaded = False
        self.wanted: tuple[str, str, str] | None = None
        self.wanted_genre = ""  # remembered genre to reselect with the remembered catalog
        self.append(label("Discover", "section-title"))
        self.type_bar, self.type_buttons = self.pill_bar()
        for name, type_ in TYPES:
            self.add_pill(self.type_bar, self.type_buttons, name, lambda type_=type_: self.set_type(type_))
        self.filters_button = Gtk.Button(label="Filters…", css_classes=["pill"])
        self.type_bar.append(self.filters_button)
        self.filters_button.connect("clicked", lambda button: edit_filters(button, self))
        self.catalog_bar, self.catalog_buttons = self.pill_bar()
        self.genre_bar, self.genre_buttons = self.pill_bar()
        self.status = label("Loading catalogs…")
        self.append(self.status)
        self.placeholder = skeleton(posters=True)
        self.append(self.placeholder)
        self.retry = Gtk.Button(label="Retry", visible=False, halign=Gtk.Align.START)
        self.retry.connect("clicked", lambda _: self.load() if self.source_error
                           else self.load_page(reset=False))
        self.append(self.retry)
        self.grid = Gtk.Grid(column_spacing=12, row_spacing=12, halign=Gtk.Align.START,
                             valign=Gtk.Align.START, margin_top=5, margin_start=5)
        self.more = Gtk.Button(label="Load more", visible=False, halign=Gtk.Align.START)
        self.more.connect("clicked", lambda _: self.load_page(reset=False))
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        content.append(self.grid)
        content.append(self.more)
        self.scroll = ScrollBody(content)
        self.append(self.scroll)
        self.cards: list[PosterCard] = []

    def pill_bar(self) -> tuple[Gtk.Box, list[Gtk.Button]]:
        bar = Gtk.Box(spacing=8, margin_start=5, margin_end=5, margin_top=3, margin_bottom=3)
        scroll = ScrollBody(bar, horizontal=True)
        self.append(scroll)
        return bar, []

    @staticmethod
    def add_pill(bar: Gtk.Box, buttons: list[Gtk.Button], name: str,
                 select: Callable[[], None]) -> Gtk.Button:
        button = Gtk.Button(label=name)
        button.add_css_class("pill")
        button.connect("clicked", lambda _: select())
        bar.append(button)
        buttons.append(button)
        return button

    @staticmethod
    def mark(buttons: list[Gtk.Button], selected: int) -> None:
        for index, button in enumerate(buttons):
            if index == selected:
                button.add_css_class("suggested-action")
            else:
                button.remove_css_class("suggested-action")

    @staticmethod
    def clear(bar: Gtk.Box, buttons: list[Gtk.Button]) -> None:
        for button in buttons:
            bar.remove(button)
        buttons.clear()

    def focus_rows(self) -> list[list[Gtk.Widget]]:
        rows: list[list[Gtk.Widget]] = [[*self.type_buttons, self.filters_button]]
        for buttons in (self.catalog_buttons, self.genre_buttons):
            if buttons:
                rows.append(buttons)
        if self.retry.get_visible():
            rows.append([self.retry])
        rows.extend(self.cards[i:i + COLUMNS] for i in range(0, len(self.cards), COLUMNS))
        if self.more.get_visible():
            rows.append([self.more])
        return rows

    def load(self) -> None:
        if self.loaded:
            return
        self.loaded = True
        self.source_error = False
        self.retry.set_visible(False)
        self.status.set_label("Loading catalogs…")
        self.status.set_visible(True)
        self.placeholder.set_visible(True)
        self.mark(self.type_buttons, 0)
        self.submit(lambda: (self.profile.list_addons(), self.profile.get_setting(VIEW_SETTING)),
                    lambda result: self.sources_ready(*result), self.failed)

    def sources_ready(self, addons: list[Addon], stored: object = None) -> None:
        self.sources = discover_sources(addons)
        # Come back to the last catalog and genre (a Home "See All" request wins).
        if isinstance(stored, dict):
            self.filters = BrowseFilters.load(stored.get("filters"))
        if self.wanted is None and isinstance(stored, dict):
            catalog = stored.get("catalog")
            if isinstance(catalog, list) and len(catalog) == 3 and all(
                    isinstance(part, str) for part in catalog):
                self.wanted = (catalog[0], catalog[1], catalog[2])
                genre = stored.get("genre")
                self.wanted_genre = genre if isinstance(genre, str) else ""
                sort = stored.get("sort")
                self.wanted_sort = sort if isinstance(sort, str) else ""
            type_ = stored.get("type")
            if type_ in [value for _, value in TYPES]:
                self.type = type_
        self.set_type(self.type)

    def show_catalog(self, addon_url: str, type_: str, catalog_id: str) -> None:
        """Select one catalog (Home "See All"), now or as soon as the catalogs have loaded."""
        self.wanted = (addon_url, type_, catalog_id)
        if self.sources:
            self.set_type("")

    def visible_sources(self) -> list[Source]:
        return [source for source in self.sources if not self.type or source.type == self.type]

    def set_type(self, type_: str) -> None:
        self.type = type_
        self.mark(self.type_buttons, [value for _, value in TYPES].index(type_))
        self.clear(self.catalog_bar, self.catalog_buttons)
        sources = self.visible_sources()
        for source in sources:
            kind = "Movies" if source.type == "movie" else "Series" if source.type == "series" \
                else source.type.title()
            self.add_pill(self.catalog_bar, self.catalog_buttons,
                          f"{source.name} · {kind} · {source.addon_name}",
                          lambda source=source: self.set_source(source))
        if not sources:
            self.generation += 1
            self.page_loading = False
            self.retry.set_visible(False)
            self.source = None
            self.clear(self.genre_bar, self.genre_buttons)
            self.reset_grid()
            self.placeholder.set_visible(False)
            self.status.set_label("No browsable catalogs. Install catalog addons in Addons.")
            self.status.set_visible(True)
            self.focus_ready()
            return
        wanted = next((source for source in sources if self.wanted ==
                       (source.addon.url, source.type, source.catalog["id"])), None)
        self.wanted = None
        selected = wanted or (self.source if self.source in sources else sources[0])
        self.set_source(selected)

    def set_source(self, source: Source) -> None:
        if self.source != source or self.wanted_sort:
            self.provider_sort = self.wanted_sort if self.wanted_sort in source.options("sort") else ""
            self.wanted_sort = ""
        self.source = source
        sources = self.visible_sources()
        self.mark(self.catalog_buttons, sources.index(source))
        self.clear(self.genre_bar, self.genre_buttons)
        genres = source.genres()
        if genres:
            names = genres if "genre" in source.required() else ["All genres", *genres]
            for name in names:
                value = "" if name == "All genres" else name
                self.add_pill(self.genre_bar, self.genre_buttons, name,
                              lambda value=value: self.set_genre(value))
        genre = "" if "genre" not in source.required() else genres[0]
        if self.wanted_genre in genres:
            genre = self.wanted_genre
        self.wanted_genre = ""
        self.set_genre(genre)

    def set_filters(self, filters: BrowseFilters) -> None:
        self.filters = filters
        self.persist()
        self.load_page(reset=True)

    def provider_sorts(self) -> list[str]:
        return self.source.options("sort") if self.source else []

    def set_sort(self, sort: str) -> None:
        self.provider_sort = sort
        self.persist()
        self.load_page(reset=True)

    def clear_filters(self) -> None:
        self.filters = BrowseFilters()
        self.provider_sort = ""
        self.wanted_genre = ""
        self.set_type("")

    def persist(self) -> None:
        source = self.source
        if source is None:
            return
        view = {"type": self.type, "genre": self.genre, "sort": self.provider_sort,
                "filters": self.filters.dump(),
                "catalog": [source.addon.url, source.type, source.catalog["id"]]}
        self.save(lambda: self.profile.set_setting(VIEW_SETTING, view), lambda _: None,
                    lambda _: None)

    def set_genre(self, genre: str) -> None:
        self.genre = genre
        self.persist()
        if self.genre_buttons and self.source is not None:
            labels = [button.get_label() for button in self.genre_buttons]
            self.mark(self.genre_buttons, labels.index(genre) if genre in labels else 0)
        self.load_page(reset=True)

    def reset_grid(self) -> None:
        for card in self.cards:
            self.grid.remove(card)
        self.cards.clear()
        self.skip = 0
        self.raw_ids.clear()
        self.more.set_visible(False)

    def load_page(self, *, reset: bool) -> None:
        source = self.source
        if source is None or self.page_loading and not reset:
            return
        if reset:
            self.reset_grid()
        self.generation += 1
        generation = self.generation
        self.page_loading = True
        self.retry.set_visible(False)
        keep_more_focus = not reset and self.more.has_focus()
        if keep_more_focus:
            self.more.set_label("Loading…")
        else:
            self.more.set_visible(False)
        self.status.set_label("Loading…")
        self.status.set_visible(True)
        self.placeholder.set_visible(not self.cards)
        extras = page_extras(source, self.genre, self.skip, self.provider_sort)
        filters = self.filters
        self.focus_ready()

        def fetch() -> list[Json]:
            if extras:
                return self.client.catalog(source.addon.url, source.type, source.catalog["id"],
                                           extras)
            return self.client.catalog(source.addon.url, source.type, source.catalog["id"])

        def loaded(metas: list[Json]) -> None:
            if generation != self.generation:
                return
            self.page_loading = False
            self.placeholder.set_visible(False)
            focused = self.more.has_focus()
            first_new = None
            raw_ids = {id_ for meta in metas if (id_ := string(meta.get("id")))}
            advances = bool(raw_ids - self.raw_ids)
            self.raw_ids.update(raw_ids)
            known = {(card.meta["type"], card.meta["id"]) for card in self.cards}
            for meta in metas:
                item_id = string(meta.get("id"))
                if (not item_id or (source.type, item_id) in known
                        or not parental.visible(meta) or not filters.matches(meta, source.type)):
                    continue
                known.add((source.type, item_id))
                card = PosterCard({**meta, "id": item_id, "type": source.type},
                                  self.images, self.scroll)
                card.connect("clicked", self.open_details)
                offset = len(self.cards)
                self.grid.attach(card, offset % COLUMNS, offset // COLUMNS, 1, 1)
                self.cards.append(card)
                first_new = first_new or card
            self.skip += len(metas)
            self.more.set_label("Load more")
            self.more.set_visible(advances and source.supports("skip"))
            if focused and first_new is not None:
                first_new.grab_focus()
            self.status.set_label("" if self.cards else
                                  "No matches in fetched pages." if metas or self.skip else
                                  "This catalog is empty.")
            self.status.set_visible(not self.cards)
            self.focus_ready()

        def failed(error: str) -> None:
            if generation != self.generation:
                return
            self.page_loading = False
            self.placeholder.set_visible(False)
            retry_focus = self.more.has_focus()
            self.more.set_visible(False)
            self.status.set_label(error)
            self.retry.set_visible(True)
            if retry_focus:
                self.retry.grab_focus()
            self.focus_ready()

        self.submit(fetch, loaded, failed)

    def failed(self, error: str) -> None:
        self.loaded = False
        self.source_error = True
        self.retry.set_visible(True)
        self.placeholder.set_visible(False)
        self.status.set_label(error)
        self.focus_ready()
