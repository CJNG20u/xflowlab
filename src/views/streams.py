"""Incremental stream picker with groups in installed addon order."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from gi.repository import Gtk, Pango

from ..jellyfin_playback import SessionInfo
from ..addons import AddonResult, Json
from ..images import ImageLoader
from ..stream_badges import Badges, parse_badges, sort_key
from .common import ScrollBody, label, picture, skeleton, string, title
from .hero import meta_line


@dataclass(frozen=True)
class Stream:
    url: str
    ytdl: bool
    headers: tuple[str, ...]
    lines: tuple[str, ...]
    unavailable: str = ""
    jellyfin: SessionInfo | None = None

    @classmethod
    def parse(cls, data: Json) -> Stream:
        url = string(data.get("url"))
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                url = ""
        except ValueError:
            url = ""
        yt_id = string(data.get("ytId"))
        ytdl = not url and bool(re.fullmatch(r"[A-Za-z0-9_-]+", yt_id))
        if ytdl:
            url = "https://www.youtube.com/watch?v=" + quote(yt_id)
        unavailable = ""
        if not url:
            unavailable = ("Torrent – needs a debrid addon" if string(data.get("infoHash"))
                           else "This stream cannot be played in xCinemaLab.")

        hints = data.get("behaviorHints")
        proxy = hints.get("proxyHeaders") if isinstance(hints, dict) else None
        request = proxy.get("request") if isinstance(proxy, dict) else None
        headers = tuple(f"{key}: {value}" for key, value in request.items()
                        if re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key)
                        and isinstance(value, str) and not any(ord(c) < 32 for c in value)
                        ) if isinstance(request, dict) else ()
        lines = tuple(dict.fromkeys(
            line.strip()
            for field in ("name", "title", "description", "quality", "size", "source")
            if isinstance(data.get(field), (str, int, float))
            for line in str(data[field]).splitlines() if line.strip()
        ))
        session = SessionInfo.parse(hints.get("xcinemaJellyfin")) if isinstance(hints, dict) else None
        return cls(url, ytdl, headers, lines or ("Stream",), unavailable, session)


@dataclass(frozen=True)
class Entry:
    position: int
    index: int
    addon_id: int
    addon_name: str
    stream: Stream
    badges: Badges
    addon_url: str = ""

    @property
    def key(self) -> tuple[int, int]:
        return self.position, self.index


ALL = "All"


class StreamsView(Gtk.Grid):
    """Split screen: title info on the left (40 %), addon chips and stream cards on the right."""

    def __init__(self, heading: str, play: Callable[[Stream, int], None],
                 retry: Callable[[], None], back: Callable[[], None],
                 focus_ready: Callable[[], None], *, meta: Json | None = None,
                 images: ImageLoader | None = None, episode: str = "",
                 chip: str = ALL, chip_changed: Callable[[str], None] | None = None) -> None:
        super().__init__(column_homogeneous=True, column_spacing=24, hexpand=True, vexpand=True)
        self.play = play
        self.focus_ready = focus_ready
        self.chip_changed = chip_changed
        self.preferred_chip = chip
        self.chip = ALL
        self.entries: dict[tuple[int, int], Entry] = {}
        self.names: dict[int, str] = {}
        self.cards: dict[tuple[int, int], Gtk.Button] = {}
        self.groups: dict[int, int] = {}
        self.errors = False
        self.attach(self.info_panel(heading, meta or {}, images, episode), 0, 0, 2, 1)
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, hexpand=True)
        self.attach(right, 2, 0, 3, 1)
        self.chip_bar = Gtk.Box(spacing=8, margin_start=5, margin_end=5, margin_top=3,
                                margin_bottom=3)
        right.append(ScrollBody(self.chip_bar, horizontal=True))
        self.chips: dict[str, Gtk.Button] = {}
        self.status = label("")
        right.append(self.status)
        # Smart Playback: "Choosing the best stream…" while it waits; hidden otherwise.
        self.auto_note = label("", "secondary")
        self.auto_note.set_visible(False)
        right.append(self.auto_note)
        self.best: tuple[int, int] | None = None
        self.placeholder = skeleton()
        right.append(self.placeholder)
        self.failure = label("")
        self.failure.set_visible(False)
        right.append(self.failure)
        self.listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10,
                               margin_start=5, margin_end=5, margin_top=5)
        self.scroll = ScrollBody(self.listing)
        right.append(self.scroll)
        actions = Gtk.Box(spacing=10)
        right.append(actions)
        self.back = Gtk.Button(label="Back")
        self.back.connect("clicked", lambda _: back())
        actions.append(self.back)
        self.retry = Gtk.Button(label="Retry")
        self.retry.connect("clicked", lambda _: retry())
        actions.append(self.retry)
        self.reset()

    @staticmethod
    def info_panel(heading: str, meta: Json, images: ImageLoader | None,
                   episode: str) -> Gtk.Widget:
        panel = Gtk.Overlay(hexpand=True, vexpand=True)
        panel.add_css_class("hero")
        panel.set_overflow(Gtk.Overflow.HIDDEN)
        panel.set_child(Gtk.Box(hexpand=True, vexpand=True))
        art = string(meta.get("background")) or string(meta.get("poster"))
        if art and images is not None:
            backdrop = picture(-1, -1)
            panel.add_overlay(backdrop)
            images.show(backdrop, art, 960, 1080)
        fade = Gtk.Box(hexpand=True, vexpand=True, can_target=False)
        fade.add_css_class("hero-fade")
        panel.add_overlay(fade)
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.END,
                       margin_start=28, margin_end=28, margin_bottom=28)
        panel.add_overlay(info)
        name = label(title(meta) if meta.get("id") else heading, "hero-title")
        logo_url = string(meta.get("logo"))
        if logo_url and images is not None:
            logo = picture(360, 100, cover=False)
            logo.set_halign(Gtk.Align.START)
            logo.set_visible(False)
            info.append(logo)

            def logo_ready(*_: object) -> None:
                logo.set_visible(logo.get_paintable() is not None)
                name.set_visible(logo.get_paintable() is None)

            logo.connect("notify::paintable", logo_ready)
            images.show(logo, logo_url, 720, 200)
        info.append(name)
        if episode:
            info.append(label(episode, "row-title"))
        if line := meta_line(meta):
            info.append(label(line, "secondary"))
        if description := string(meta.get("description")):
            text = label(description)
            text.set_lines(6)
            text.set_ellipsize(Pango.EllipsizeMode.END)
            info.append(text)
        return panel

    def focus_rows(self) -> list[list[Gtk.Widget]]:
        rows: list[list[Gtk.Widget]] = []
        if self.chips:
            rows.append(list(self.chips.values()))
        rows.extend([card] for card in self.visible_cards())
        rows.append([self.back] + ([self.retry] if self.retry.get_visible() else []))
        return rows

    def visible_cards(self) -> list[Gtk.Button]:
        return [self.cards[key] for key in self.ordered()
                if key in self.cards and self.cards[key].get_sensitive()]

    def ordered(self) -> list[tuple[int, int]]:
        entries = [entry for entry in self.entries.values()
                   if self.chip == ALL or self.names.get(entry.position) == self.chip]
        entries.sort(key=lambda entry: sort_key(entry.position, entry.index, entry.badges))
        return [entry.key for entry in entries]

    def reset(self) -> None:
        self.entries.clear()
        self.names.clear()
        self.groups.clear()
        self.render_chips()
        self.render_list()
        self.errors = False
        self.retry.set_visible(False)
        self.failure.set_visible(False)
        self.placeholder.set_visible(True)
        self.status.set_label("Loading streams…")
        self.status.set_visible(True)
        self.focus_ready()

    def add_result(self, result: AddonResult) -> None:
        if result.error:
            self.errors = True
            return
        if not result.data:
            return
        self.names[result.position] = result.name
        count = 0
        for index, data in enumerate(result.data):
            if not isinstance(data, dict):
                continue
            stream = Stream.parse(data)
            hints = data.get("behaviorHints")
            size = hints.get("videoSize") if isinstance(hints, dict) else None
            text = " ".join(str(data.get(field) or "") for field in ("name", "title", "description"))
            self.entries[(result.position, index)] = Entry(
                result.position, index, result.addon.id, result.name, stream,
                parse_badges(text, size), result.addon.url)
            count += 1
        self.groups[result.position] = count
        self.render_chips()
        self.render_list()
        if any(entry.stream.url and not entry.stream.unavailable for entry in self.entries.values()):
            self.placeholder.set_visible(False)
        self.focus_ready()

    def render_chips(self) -> None:
        focused = next((name for name, chip in self.chips.items() if chip.has_focus()), None)
        for chip in self.chips.values():
            self.chip_bar.remove(chip)
        self.chips.clear()
        names = [self.names[position] for position in sorted(self.names)]
        if self.chip != ALL and self.chip not in names:
            self.chip = ALL
        if self.preferred_chip in names and self.chip == ALL:
            self.chip = self.preferred_chip
        if not names:
            return
        options = [(ALL, len(self.entries))] + [
            (self.names[position], self.groups.get(position, 0)) for position in sorted(self.names)]
        for name, count in options:
            chip = Gtk.Button(label=f"{name} ({count})")
            chip.add_css_class("pill")
            if name == self.chip:
                chip.add_css_class("suggested-action")
            chip.connect("clicked", lambda _, name=name: self.select_chip(name))
            self.chip_bar.append(chip)
            self.chips[name] = chip
        if focused in self.chips:
            self.chips[focused].grab_focus()

    def select_chip(self, name: str) -> None:
        self.chip = name
        self.preferred_chip = name
        if self.chip_changed is not None:
            self.chip_changed(name)
        for chip_name, chip in self.chips.items():
            if chip_name == name:
                chip.add_css_class("suggested-action")
            else:
                chip.remove_css_class("suggested-action")
        self.render_list()
        self.focus_ready()

    def render_list(self) -> None:
        root = self.get_root()
        focus = root.get_focus() if isinstance(root, Gtk.Window) else None
        focused = next((key for key, card in self.cards.items() if card is focus), None)
        had_cards = bool(self.visible_cards())
        while child := self.listing.get_first_child():
            self.listing.remove(child)
        self.cards.clear()
        for key in self.ordered():
            card = self.card(self.entries[key])
            self.listing.append(card)
            self.cards[key] = card
        cards = self.visible_cards()
        if focused in self.cards and self.cards[focused].get_sensitive():
            self.cards[focused].grab_focus()
        elif cards and not had_cards and (self.back.has_focus() or focus is None):
            cards[0].grab_focus()

    def card(self, entry: Entry) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("stream-card")
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        labels = entry.badges.labels()
        if entry.key == self.best:
            labels = ["Best match", *labels]
        if labels:
            badges = Gtk.Box(spacing=6)
            for text in labels:
                badge = Gtk.Label(label=text)
                badge.add_css_class("badge")
                badges.append(badge)
            body.append(badges)
        lines = entry.stream.lines
        heading = label(lines[0])
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_lines(2)
        body.append(heading)
        for line in lines[1:3]:
            detail = label(line, "secondary")
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            body.append(detail)
        source = label(entry.stream.unavailable or entry.addon_name, "secondary")
        body.append(source)
        button.set_child(body)
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               [" ".join([*labels, *lines[:2], entry.addon_name])])
        if entry.stream.unavailable:
            button.set_sensitive(False)
        else:
            button.connect("clicked", lambda _: self.play(entry.stream, entry.addon_id))
        return button

    def finish(self, error: str = "") -> None:
        available = bool(self.visible_cards()) or any(
            not entry.stream.unavailable for entry in self.entries.values())
        message = error or ("Some addons could not be loaded." if self.errors else "")
        if not available and not message:
            message = "No playable streams found." if self.entries else "No streams found."
        self.placeholder.set_visible(False)
        self.status.set_label(message)
        self.status.set_visible(bool(message))
        self.retry.set_visible(bool(error or self.errors or not available))
        self.focus_ready()

    def show_failure(self, reason: str) -> None:
        self.failure.set_label(f"Playback failed. {reason}")
        self.failure.set_visible(True)
        self.retry.set_visible(True)
        self.focus_ready()

    def set_auto_note(self, text: str) -> None:
        self.auto_note.set_label(text)
        self.auto_note.set_visible(bool(text))

    def mark_best(self, key: tuple[int, int] | None) -> None:
        """Label the stream Smart Playback ranks first (redraws only when it changes)."""
        if key != self.best:
            self.best = key
            self.render_list()

    def entry_for(self, stream: Stream) -> Entry | None:
        return next((entry for entry in self.entries.values() if entry.stream is stream), None)
