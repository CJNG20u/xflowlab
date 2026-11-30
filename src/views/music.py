"""TV music carousels with square art and focusable, paged lists."""
from __future__ import annotations

from collections.abc import Callable

from gi.repository import Gtk, Pango

from .. import layout
from ..images import ImageLoader
from ..music_library import PAGE_SIZE, MusicItem
from ..playback_logic import format_time
from .common import Job, Row, ScrollBody, card_frame, label, make_row


class MusicView(ScrollBody):
    def __init__(self, heading: str, images: ImageLoader, submit: Job,
                 artwork: Callable[[str], str], opened: Callable[[MusicItem], None],
                 focus_ready: Callable[[], None]) -> None:
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        super().__init__(self.content)
        self.add_css_class("music-library")
        self.content.append(label(heading, "section-title"))
        self.images, self.submit, self.artwork = images, submit, artwork
        self.opened, self.focus_ready = opened, focus_ready
        self.rows: list[Row] = []
        self.control_rows: list[list[Gtk.Widget]] = []
        self.entries: dict[Gtk.Button, MusicItem] = {}
        self.playlist: MusicItem | None = None
        self.entry_positions: dict[Gtk.Button, int] = {}
        self.current_song: Callable[[], str] = lambda: ""
        self.playing: list[Gtk.Button] = []

    def focus_rows(self) -> list[list[Gtk.Widget]]:
        groups = (*self.control_rows, *(row.buttons for row in self.rows))
        rows = []
        for group in groups:
            visible = [button for button in group if button.get_visible() and button.is_sensitive()]
            if visible:
                rows.append(group if len(visible) == len(group) else visible)
        return rows

    def buttons(self, actions: list[tuple[str, Callable[[Gtk.Button], None]]]) -> None:
        for start in range(0, len(actions), 5):
            controls = []
            bar = Gtk.Box(spacing=10)
            for title, action in actions[start:start + 5]:
                button = Gtk.Button(label=title, css_classes=["pill"])
                button.connect("clicked", action)
                bar.append(button)
                controls.append(button)
            self.content.append(bar)
            self.control_rows.append(controls)

    def add_row(self, title: str, load: Callable[[int], list[MusicItem]], *,
                lazy: bool = False, paged: bool = True, duplicates: bool = False) -> None:
        row = make_row(title, self.content)
        self.rows.append(row)
        offset = 0
        known: set[tuple[str, str]] = set()
        more = Gtk.Button(label="Load more", css_classes=["pill"])
        waiting = False

        def fetch() -> None:
            nonlocal waiting
            if waiting:
                return
            waiting = True
            more.set_label("Loading…")
            row.message("Loading…")

            def loaded(results: list[MusicItem]) -> None:
                nonlocal offset, waiting
                waiting = False
                focused = more.has_focus()
                first = None
                if more in row.buttons:
                    row.items.remove(more)
                    row.buttons.remove(more)
                for index, item in enumerate(results, offset):
                    key = item.kind, item.id
                    if key in known and not duplicates:
                        continue
                    known.add(key)
                    button = self.card(row, item)
                    if duplicates:
                        self.entry_positions[button] = index
                    first = first or button
                offset += PAGE_SIZE
                row.message("" if known else "No items available.")
                if paged and first is not None and len(results) >= PAGE_SIZE:
                    more.set_label("Load more")
                    row.append(more)
                if focused and first is not None:
                    first.grab_focus()
                self.focus_ready()

            def failed(error: str) -> None:
                nonlocal waiting
                waiting = False
                more.set_label("Retry")
                row.message(error)
                if more not in row.buttons:
                    row.append(more)
                self.focus_ready()

            page = offset
            self.submit(lambda: load(page), loaded, failed)

        more.connect("clicked", lambda _: fetch())
        row.message("Loading…")
        if lazy:
            self.when_visible(row.box, fetch)
        else:
            fetch()

    def card(self, row: Row, item: MusicItem) -> Gtk.Button:
        button = Gtk.Button(css_classes=["poster"])
        size = layout.current.px(layout.current.poster_width)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, width_request=size)
        if item.kind != "song":
            frame, art = card_frame(size, size)
            box.append(frame)
            url = self.artwork(item.artwork)
            if url:
                row.scroll.when_visible(art, lambda: self.images.show(art, url, size * 2, size * 2))
        title = f"{item.track}. {item.title}" if item.kind == "song" and item.track else item.title
        caption = label(title)
        caption.set_ellipsize(Pango.EllipsizeMode.END)
        caption.set_max_width_chars(16)
        box.append(caption)
        parts = [item.artist, item.album if item.kind == "song" else "",
                 format_time(item.duration) if item.duration else "", "★" if item.starred else ""]
        subtitle = " · ".join(filter(None, parts))
        if subtitle:
            secondary = label(subtitle, "card-subtitle")
            secondary.set_ellipsize(Pango.EllipsizeMode.END)
            secondary.set_max_width_chars(18)
            box.append(secondary)
        button.set_child(box)
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"{title} {subtitle}".strip()])
        button.connect("clicked", lambda _: self.opened(item))
        self.entries[button] = item
        if item.kind == "song" and item.id == self.current_song():
            button.add_css_class("suggested-action")
            self.playing.append(button)
        row.append(button)
        return button

    def mark_playing(self) -> None:
        for button in self.playing:
            button.remove_css_class("suggested-action")
        song_id = self.current_song()
        self.playing = [button for button, item in self.entries.items()
                        if item.kind == "song" and item.id == song_id]
        for button in self.playing:
            button.add_css_class("suggested-action")

    def cover(self, cover_id: str) -> None:
        size = layout.current.px(layout.current.poster_width)
        frame, art = card_frame(size, size)
        self.content.append(frame)
        url = self.artwork(cover_id)
        if url:
            self.images.show(art, url, size * 2, size * 2)

    def info(self, text: str) -> None:
        note = label(text, "secondary")
        note.set_wrap(True)
        self.content.append(note)
