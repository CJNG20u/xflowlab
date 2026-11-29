"""Home hero text that follows the focused poster; the artwork is drawn by the window stage."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import GLib, Gtk, Pango

from ..addons import Json
from ..images import ImageLoader
from .common import label, picture, string, title

PREVIEW_DELAY_MS = 400
# Below this window height the hero would push the first rows off screen.
MIN_WINDOW_HEIGHT = 700


def meta_line(meta: Json, *, rating: bool = True) -> str:
    """"2019 · 2h 12m · Drama, Crime · ★ 8.1" from whatever the addon provided."""
    parts = []
    year = string(meta.get("releaseInfo")) or str(meta.get("year") or "").strip()
    if year:
        parts.append(year)
    runtime = string(meta.get("runtime"))
    if runtime:
        parts.append(runtime)
    genres = meta.get("genres") or meta.get("genre")
    if isinstance(genres, list):
        names = [genre for genre in genres if isinstance(genre, str) and genre.strip()]
        if names:
            parts.append(", ".join(names[:3]))
    value = imdb_rating(meta)
    if rating and value:
        parts.append(f"★ {value}")
    return " · ".join(parts)


def imdb_rating(meta: Json) -> str:
    value = string(str(meta.get("imdbRating") or ""))
    return "" if value in ("", "0", "0.0") else value


def artwork(meta: Json) -> str:
    return string(meta.get("background")) or string(meta.get("poster"))


class Hero(Gtk.Box):
    """Logo or title, details line with an IMDb badge, and a 3-line synopsis.

    Display-only: OK on the focused poster opens Details, holding OK opens quick actions.
    ``show_art`` receives the backdrop URL so the window can draw it full-bleed behind the page.
    """

    def __init__(self, images: ImageLoader, show_art: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                         valign=Gtk.Align.END, halign=Gtk.Align.START)
        self.images = images
        self.show_art = show_art
        self.add_css_class("home-hero")
        # The spacer gives the hero its height; the text sits at its bottom.
        self.spacer = Gtk.Box(vexpand=True)
        self.append(self.spacer)
        self.logo = picture(460, 150, cover=False)
        self.logo.set_halign(Gtk.Align.START)
        self.logo.set_visible(False)
        self.append(self.logo)
        self.name = label("", "hero-title")
        self.name.set_max_width_chars(28)
        self.append(self.name)
        details = Gtk.Box(spacing=12)
        self.details = label("", "hero-meta")
        self.details.set_hexpand(False)
        details.append(self.details)
        self.rating = Gtk.Label(visible=False)
        self.rating.add_css_class("imdb-badge")
        details.append(self.rating)
        self.append(details)
        self.synopsis = label("", "hero-synopsis")
        self.synopsis.set_lines(3)
        self.synopsis.set_ellipsize(Pango.EllipsizeMode.END)
        self.synopsis.set_max_width_chars(58)
        self.append(self.synopsis)
        self.current = ""
        self.timer = 0
        self.logo_url = ""
        self.logo.connect("notify::paintable", self.logo_ready)
        self.connect("destroy", lambda *_: self.cancel())

    def set_height(self, height: int) -> None:
        self.set_size_request(-1, height)

    def cancel(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def preview(self, meta: Json, *, immediate: bool = False) -> None:
        """Show meta after the focus has rested on it, so fast scrolling stays smooth."""
        self.cancel()
        if immediate or not self.current:
            self.show(meta)
            return

        def apply() -> bool:
            self.timer = 0
            self.show(meta)
            return GLib.SOURCE_REMOVE

        self.timer = GLib.timeout_add(PREVIEW_DELAY_MS, apply)

    def logo_ready(self, *_args: object) -> None:
        # Swap the title for the logo only once a logo has actually loaded.
        loaded = bool(self.logo_url) and self.logo.get_paintable() is not None
        self.logo.set_visible(loaded)
        self.name.set_visible(not loaded)

    def show(self, meta: Json) -> None:
        key = f"{meta.get('type')}:{meta.get('id')}"
        if key == self.current:
            return
        self.current = key
        self.logo_url = string(meta.get("logo"))
        self.logo.set_paintable(None)
        self.name.set_label(title(meta))
        self.details.set_label(meta_line(meta, rating=False))
        self.details.set_visible(bool(self.details.get_label()))
        rating = imdb_rating(meta)
        self.rating.set_label(f"IMDb {rating}")
        self.rating.set_visible(bool(rating))
        self.synopsis.set_label(string(meta.get("description")))
        self.synopsis.set_visible(bool(self.synopsis.get_label()))
        self.show_art(artwork(meta))
        if self.logo_url:
            self.images.show(self.logo, self.logo_url, 920, 300)
