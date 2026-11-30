"""An actor's page: their films and series (from Trakt), as poster rows."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk

from .. import parental
from ..addons import Json
from ..images import ImageLoader
from .common import PosterCard, ScrollBody, label, skeleton


class PersonView(ScrollBody):
    def __init__(self, person: dict[str, str], images: ImageLoader,
                 open_card: Callable[[PosterCard], None],
                 hydrate: Callable[[ScrollBody, PosterCard], None],
                 focus_ready: Callable[[], None]) -> None:
        self.body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        super().__init__(self.body)
        self.person = person
        self.images = images
        self.open_card = open_card
        self.hydrate = hydrate
        self.focus_ready = focus_ready
        self.rows: list[list[Gtk.Button]] = []
        self.body.append(label(person["name"], "section-title"))
        self.status = label("Loading…")
        self.body.append(self.status)
        self.placeholder = skeleton()
        self.body.append(self.placeholder)
        self.retry_button: Gtk.Button | None = None

    def focus_rows(self) -> list[list[Gtk.Button]]:
        if self.retry_button is not None:
            return [[self.retry_button]]
        return [row for row in self.rows if row]

    def failed(self, error: str, retry: Callable[[], None]) -> None:
        self.placeholder.set_visible(False)
        self.status.set_label(error)
        if self.retry_button is None:
            self.retry_button = Gtk.Button(label="Retry", halign=Gtk.Align.START)
            self.retry_button.connect("clicked", lambda _: retry())
            self.body.append(self.retry_button)
        self.focus_ready()

    def loading(self) -> None:
        if self.retry_button is not None:
            self.body.remove(self.retry_button)
            self.retry_button = None
        self.status.set_label("Loading…")
        self.placeholder.set_visible(True)

    def set_credits(self, metas: list[Json]) -> None:
        self.placeholder.set_visible(False)
        visible = [meta for meta in metas if parental.visible(meta)]
        self.status.set_visible(not visible)
        self.status.set_label("No titles found.")
        for type_, name in (("movie", "Movies"), ("series", "Series")):
            items = [meta for meta in visible if meta["type"] == type_]
            if not items:
                continue
            self.body.append(label(name, "row-title"))
            box = Gtk.Box(spacing=12, margin_start=5, margin_top=5, margin_bottom=5)
            scroll = ScrollBody(box, horizontal=True)
            self.body.append(scroll)
            row: list[Gtk.Button] = []
            for meta in items:
                card = PosterCard(meta, self.images, scroll,
                                  subtitle=str(meta.get("releaseInfo") or ""))
                card.connect("clicked", self.open_card)
                box.append(card)
                row.append(card)
                self.hydrate(scroll, card)
            self.rows.append(row)
        self.focus_ready()
