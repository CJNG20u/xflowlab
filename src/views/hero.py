"""Home hero banner that follows the focused poster."""
from __future__ import annotations

from gi.repository import GLib, Gtk, Pango

from ..addons import Json
from ..images import ImageLoader
from .common import label, picture, string, title

PREVIEW_DELAY_MS = 400
# Below this window height the hero would push the first rows off screen.
MIN_WINDOW_HEIGHT = 700


def meta_line(meta: Json) -> str:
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
    rating = string(str(meta.get("imdbRating") or ""))
    if rating and rating not in ("0", "0.0"):
        parts.append(f"★ {rating}")
    return " · ".join(parts)


class Hero(Gtk.Overlay):
    """Display-only: OK on the focused poster opens Details, holding OK opens quick actions."""

    def __init__(self, images: ImageLoader) -> None:
        super().__init__()
        self.images = images
        self.add_css_class("hero")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        # Size comes only from this spacer: overlay children never grow the banner, so a large
        # backdrop can't push the rows below it off screen.
        self.spacer = Gtk.Box(hexpand=True)
        self.set_child(self.spacer)
        self.backdrop = picture(-1, -1)
        self.add_overlay(self.backdrop)
        fade = Gtk.Box(hexpand=True, vexpand=True, can_target=False)
        fade.add_css_class("hero-fade")
        self.add_overlay(fade)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                       halign=Gtk.Align.START, valign=Gtk.Align.END,
                       margin_start=36, margin_bottom=28, width_request=560)
        self.add_overlay(info)
        self.logo = picture(420, 110, cover=False)
        self.logo.set_halign(Gtk.Align.START)
        info.append(self.logo)
        self.name = label("", "hero-title")
        info.append(self.name)
        self.details = label("", "secondary")
        info.append(self.details)
        self.synopsis = label("")
        self.synopsis.set_lines(3)
        self.synopsis.set_ellipsize(Pango.EllipsizeMode.END)
        self.synopsis.set_max_width_chars(60)
        info.append(self.synopsis)
        hint = label("OK  Details     Hold OK  More", "secondary")
        hint.add_css_class("hero-hint")
        info.append(hint)
        self.current = ""
        self.timer = 0
        self.connect("destroy", lambda *_: self.cancel())

    def set_height(self, height: int) -> None:
        self.spacer.set_size_request(-1, height)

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

    def show(self, meta: Json) -> None:
        key = f"{meta.get('type')}:{meta.get('id')}"
        if key == self.current:
            return
        self.current = key
        self.backdrop.set_paintable(None)
        self.logo.set_paintable(None)
        logo = string(meta.get("logo"))
        self.logo.set_visible(bool(logo))
        self.name.set_visible(not logo)
        self.name.set_label(title(meta))
        self.details.set_label(meta_line(meta))
        self.details.set_visible(bool(self.details.get_label()))
        self.synopsis.set_label(string(meta.get("description")))
        self.synopsis.set_visible(bool(self.synopsis.get_label()))
        art = string(meta.get("background")) or string(meta.get("poster"))
        if art:
            self.images.show(self.backdrop, art, 1280, 720)
        if logo:
            self.images.show(self.logo, logo, 840, 220)

        def fallback(*_args: object) -> None:
            # A logo URL that fails to load falls back to the plain title.
            if self.logo.get_paintable() is None:
                self.name.set_visible(True)

        if logo:
            GLib.timeout_add_seconds(3, lambda: (fallback(), GLib.SOURCE_REMOVE)[1])
