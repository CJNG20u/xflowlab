"""Incremental stream picker with groups in installed addon order."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from gi.repository import Gtk

from ..addons import AddonResult, Json
from .common import ScrollBody, label, skeleton, string


@dataclass(frozen=True)
class Stream:
    url: str
    ytdl: bool
    headers: tuple[str, ...]
    lines: tuple[str, ...]
    unavailable: str = ""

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
        return cls(url, ytdl, headers, lines or ("Stream",), unavailable)


class StreamsView(ScrollBody):
    def __init__(self, heading: str, play: Callable[[Stream, int], None],
                 retry: Callable[[], None], back: Callable[[], None],
                 focus_ready: Callable[[], None]) -> None:
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        super().__init__(body)
        self.play = play
        self.focus_ready = focus_ready
        self.groups: dict[int, tuple[Gtk.Box, list[Gtk.Button]]] = {}
        self.errors = False
        body.append(label(heading, "section-title"))
        self.status = label("")
        body.append(self.status)
        self.placeholder = skeleton()
        body.append(self.placeholder)
        self.failure = label("")
        self.failure.set_visible(False)
        body.append(self.failure)
        self.listing = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        body.append(self.listing)
        actions = Gtk.Box(spacing=10)
        body.append(actions)
        self.back = Gtk.Button(label="Back")
        self.back.connect("clicked", lambda _: back())
        actions.append(self.back)
        self.retry = Gtk.Button(label="Retry")
        self.retry.connect("clicked", lambda _: retry())
        actions.append(self.retry)
        self.reset()

    def focus_rows(self) -> list[list[Gtk.Button]]:
        return [[button] for position in sorted(self.groups)
                for button in self.groups[position][1]] + [
                    [self.back] + ([self.retry] if self.retry.get_visible() else [])]

    def reset(self) -> None:
        for group, _ in self.groups.values():
            self.listing.remove(group)
        self.groups.clear()
        self.errors = False
        self.retry.set_visible(False)
        self.failure.set_visible(False)
        self.placeholder.set_visible(True)
        self.status.set_label("Loading streams…")
        self.status.set_visible(True)
        self.focus_ready()

    def add_result(self, result: AddonResult) -> None:
        had_playable = any(buttons for _, buttons in self.groups.values())
        group = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        group.append(label(result.name, "row-title"))
        buttons: list[Gtk.Button] = []
        if result.error:
            self.errors = True
            group.append(label(str(result.error)))
        elif result.data:
            for data in result.data:
                stream = Stream.parse(data)
                button = Gtk.Button()
                summary = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
                for line in stream.lines:
                    summary.append(label(line))
                if stream.unavailable:
                    summary.append(label(stream.unavailable))
                    button.set_sensitive(False)
                else:
                    button.connect("clicked", lambda _, stream=stream:
                                   self.play(stream, result.addon.id))
                    buttons.append(button)
                button.set_child(summary)
                group.append(button)
        else:
            return

        previous = max((p for p in self.groups if p < result.position), default=None)
        self.listing.insert_child_after(group, self.groups[previous][0] if previous is not None
                                        else None)
        self.groups[result.position] = (group, buttons)
        if buttons:
            self.placeholder.set_visible(False)
        if not had_playable and buttons and self.back.has_focus():
            buttons[0].grab_focus()
        self.focus_ready()

    def finish(self, error: str = "") -> None:
        available = any(buttons for _, buttons in self.groups.values())
        message = error or ("Some addons could not be loaded." if self.errors else "")
        if not available and not message:
            message = "No playable streams found." if self.groups else "No streams found."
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
