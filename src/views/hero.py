"""Home hero text in the upper-left; the artwork is drawn full-bleed by the window stage."""
from __future__ import annotations

import re
from collections.abc import Callable
from concurrent.futures import Future

from gi.repository import GLib, Gtk, Pango

from .. import layout
from ..addons import Json
from ..images import ImageLoader
from .common import label, restart_animation, string, title

PREVIEW_DELAY_MS = 350
# Below this window height the hero would push the first rows off screen.
MIN_WINDOW_HEIGHT = 700


def runtime_text(value: object) -> str:
    """"142 min" / 142 → "2h 22m"; unknown formats pass through unchanged."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        minutes = int(value)
    else:
        text = string(value)
        match = re.fullmatch(r"(\d+)\s*(?:min|mins|minutes|m)?", text, re.IGNORECASE)
        if not match:
            return text
        minutes = int(match.group(1))
    if minutes <= 0:
        return ""
    hours, rest = divmod(minutes, 60)
    return f"{hours}h {rest:02d}m" if hours else f"{rest}m"


def meta_line(meta: Json, *, rating: bool = True) -> str:
    """"Movie · Drama · 2h 22m · 1994" (+ " · ★ 8.1" when ``rating``)."""
    parts = []
    kind = {"movie": "Movie", "series": "Series"}.get(str(meta.get("type") or ""))
    if kind:
        parts.append(kind)
    genres = meta.get("genres") or meta.get("genre")
    if isinstance(genres, list):
        names = [genre for genre in genres if isinstance(genre, str) and genre.strip()]
        if names:
            parts.append(", ".join(names[:2]))
    runtime = runtime_text(meta.get("runtime"))
    if runtime:
        parts.append(runtime)
    year = string(meta.get("releaseInfo")) or str(meta.get("year") or "").strip()
    if year:
        parts.append(year)
    value = imdb_rating(meta)
    if rating and value:
        parts.append(f"★ {value}")
    return " · ".join(parts)


def imdb_rating(meta: Json) -> str:
    value = string(str(meta.get("imdbRating") or ""))
    return "" if value in ("", "0", "0.0") else value


def artwork(meta: Json) -> str:
    return string(meta.get("background")) or string(meta.get("poster"))


def logo_size(aspect: float, max_width: int, max_height: int) -> tuple[int, int]:
    """Largest size with the logo's own aspect ratio inside the box (never stretched)."""
    if aspect <= 0:
        return max_width, max_height
    width = min(max_width, round(max_height * aspect))
    return width, max(1, round(width / aspect))


class Hero(Gtk.Box):
    """Display-only: it follows focus. OK on the focused card opens Details."""

    def __init__(self, images: ImageLoader, show_art: Callable[[str], None], *,
                 fetch_ratings: Callable[[Json, Callable[[str], None]], Future[str] | None] | None = None,
                 fetch_artwork: Callable[[Json, Callable[[Json], None]], Future[Json] | None] | None = None
                 ) -> None:
        size = layout.current
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(14),
                         valign=Gtk.Align.START, halign=Gtk.Align.START,
                         margin_start=size.px(size.focus_pad))
        self.images = images
        self.show_art = show_art
        self.fetch_ratings = fetch_ratings
        self.fetch_artwork = fetch_artwork
        self.art_revision = 0
        self.art_job: Future[Json] | None = None
        self.ratings_job: Future[str] | None = None
        self.rating_meta: Json = {}
        self.rating_revision = 0
        self.add_css_class("home-hero")
        # A fixed box sized to the loaded logo's aspect ratio keeps it left-aligned and bounded.
        self.logo_box = Gtk.Box(halign=Gtk.Align.START)
        self.logo_frame = Gtk.Overlay(child=self.logo_box, halign=Gtk.Align.START, visible=False)
        self.logo = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.CONTAIN)
        self.logo_frame.add_overlay(self.logo)
        self.append(self.logo_frame)
        self.name = label("", "hero-title")
        self.name.set_max_width_chars(26)
        self.append(self.name)
        details = Gtk.Box(spacing=size.px(10))
        self.details = label("", "hero-meta")
        self.details.set_hexpand(False)
        self.details.set_wrap(False)
        details.append(self.details)
        self.rating_badge = Gtk.Label(label="IMDb", visible=False)
        self.rating_badge.add_css_class("imdb-badge")
        details.append(self.rating_badge)
        self.rating = Gtk.Label(visible=False)
        self.rating.add_css_class("imdb-score")
        details.append(self.rating)
        self.append(details)
        self.extra_ratings = label("", "hero-meta")
        self.extra_ratings.set_visible(False)
        self.append(self.extra_ratings)
        self.synopsis = label("", "hero-synopsis")
        self.synopsis.set_lines(3)
        self.synopsis.set_ellipsize(Pango.EllipsizeMode.END)
        self.synopsis.set_size_request(size.px(size.synopsis_width), -1)
        self.synopsis.set_max_width_chars(70)
        self.append(self.synopsis)
        self.current = ""
        self.timer = 0
        self.logo_url = ""
        self.logo.connect("notify::paintable", self.logo_ready)
        self.connect("destroy", lambda *_: self.cancel_requests())

    def cancel(self) -> None:
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0

    def cancel_requests(self) -> None:
        self.cancel()
        self.art_revision += 1
        self.rating_revision += 1
        for job in (self.art_job, self.ratings_job):
            if job is not None:
                job.cancel()

    def preview(self, meta: Json, *, immediate: bool = False) -> None:
        """Show meta once focus rests on it, so fast scrolling stays smooth."""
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
        paintable = self.logo.get_paintable()
        loaded = bool(self.logo_url) and paintable is not None
        if loaded:
            size = layout.current
            width, height = logo_size(paintable.get_intrinsic_aspect_ratio(),
                                      size.px(size.logo_width), size.px(size.logo_height))
            self.logo_box.set_size_request(width, height)
        self.logo_frame.set_visible(loaded)
        self.name.set_visible(not loaded)

    def refresh_ratings(self) -> None:
        if self.ratings_job is not None:
            self.ratings_job.cancel()
            self.ratings_job = None
        self.rating_revision += 1
        revision = self.rating_revision
        self.extra_ratings.set_visible(False)

        def ready(text: str) -> None:
            if revision == self.rating_revision:
                self.extra_ratings.set_label(text)
                self.extra_ratings.set_visible(bool(text))

        if self.fetch_ratings is not None and self.rating_meta:
            self.ratings_job = self.fetch_ratings(self.rating_meta, ready)

    def show(self, meta: Json) -> None:
        key = f"{meta.get('type')}:{meta.get('id')}"
        if key == self.current and meta == self.rating_meta:
            return
        self.current = key
        self.rating_meta = meta
        self.refresh_ratings()
        self.name.set_label(title(meta))
        self.refresh_artwork()
        self.details.set_label(meta_line(meta, rating=False))
        self.details.set_visible(bool(self.details.get_label()))
        rating = imdb_rating(meta)
        self.rating.set_label(rating)
        self.rating.set_visible(bool(rating))
        self.rating_badge.set_visible(bool(rating))
        self.synopsis.set_label(string(meta.get("description")))
        self.synopsis.set_visible(bool(self.synopsis.get_label()))
        restart_animation(self, "hero-enter")

    def refresh_artwork(self) -> None:
        if self.art_job is not None:
            self.art_job.cancel()
            self.art_job = None
        self.art_revision += 1
        revision = self.art_revision
        meta = self.rating_meta
        if not meta:
            return
        self.apply_artwork(meta)

        def ready(enriched: Json) -> None:
            if revision == self.art_revision:
                self.apply_artwork(enriched)

        if self.fetch_artwork is not None:
            self.art_job = self.fetch_artwork(meta, ready)

    def apply_artwork(self, meta: Json) -> None:
        self.show_art(artwork(meta))
        logo = string(meta.get("logo"))
        if logo == self.logo_url:
            return
        self.logo_url = logo
        self.logo.set_paintable(None)
        self.logo_ready()
        if logo:
            size = layout.current
            self.images.show(self.logo, logo, size.px(size.logo_width) * 2,
                             size.px(size.logo_height) * 2,
                             current=lambda: self.logo_url == logo)
