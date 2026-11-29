"""Shared remote browsing widgets."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from ..addons import Json
from ..images import ImageLoader
from gi.repository import Gdk, Gtk, Pango  # noqa: E402


Job = Callable[[Callable, Callable, Callable[[str], None]], None]


def label(value: str, css: str = "") -> Gtk.Label:
    widget = Gtk.Label(label=value, xalign=0, wrap=True)
    if css:
        widget.add_css_class(css)
    return widget


def skeleton(*, posters: bool = False) -> Gtk.Box:
    """Static loading placeholders kept out of the focus order."""
    group = Gtk.Box(spacing=12, orientation=Gtk.Orientation.HORIZONTAL if posters
                    else Gtk.Orientation.VERTICAL, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    for width in ((140, 140, 140) if posters else (260, 200, 230)):
        block = Gtk.Box(width_request=width, height_request=210 if posters else 18,
                        halign=Gtk.Align.START)
        block.add_css_class("skeleton")
        group.append(block)
    return group


def string(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def title(meta: Json) -> str:
    return string(meta.get("name")) or string(meta.get("title")) or str(meta["id"])


def picture(width: int, height: int, *, cover: bool = True) -> Gtk.Picture:
    widget = Gtk.Picture(can_shrink=True, accessible_role=Gtk.AccessibleRole.PRESENTATION)
    widget.set_size_request(width, height)
    widget.set_content_fit(Gtk.ContentFit.COVER if cover else Gtk.ContentFit.CONTAIN)
    return widget


class ScrollBody(Gtk.ScrolledWindow):
    """Scroll focused controls into view and schedule work as widgets become visible."""

    def __init__(self, body: Gtk.Widget, *, horizontal: bool = False) -> None:
        super().__init__(
            hexpand=True,
            vexpand=not horizontal,
            hscrollbar_policy=Gtk.PolicyType.AUTOMATIC if horizontal else Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.NEVER if horizontal else Gtk.PolicyType.AUTOMATIC,
        )
        self.viewport = Gtk.Viewport(child=body, scroll_to_focus=True)
        self.set_child(self.viewport)
        self._pending: list[tuple[Gtk.Widget, Callable[[], None]]] = []
        self._checked_at = 0

    def when_visible(self, widget: Gtk.Widget, callback: Callable[[], None]) -> None:
        if not self._pending:
            self.add_tick_callback(self._check_visible)
        self._pending.append((widget, callback))

    def _check_visible(self, _widget: Gtk.Widget, clock: Gdk.FrameClock) -> bool:
        now = clock.get_frame_time()
        if now - self._checked_at < 100_000:
            return True
        self._checked_at = now
        pending, self._pending = self._pending, []
        ready = []
        for widget, callback in pending:
            if not widget.is_ancestor(self):
                continue
            if self._is_visible(widget):
                ready.append(callback)
            else:
                self._pending.append((widget, callback))
        keep = bool(self._pending)
        for callback in ready:
            callback()
        return keep

    @staticmethod
    def _is_visible(widget: Gtk.Widget) -> bool:
        if not widget.get_mapped():
            return False
        parent = widget.get_parent()
        while parent is not None:
            if isinstance(parent, Gtk.Viewport):
                fits, bounds = widget.compute_bounds(parent)
                if (not fits or bounds.get_x() >= parent.get_width()
                        or bounds.get_x() + bounds.get_width() <= 0
                        or bounds.get_y() >= parent.get_height()
                        or bounds.get_y() + bounds.get_height() <= 0):
                    return False
            parent = parent.get_parent()
        return True


class PosterCard(Gtk.Button):
    def __init__(self, meta: Json, images: ImageLoader, row: ScrollBody,
                 *, subtitle: str = "") -> None:
        super().__init__()
        self.add_css_class("poster")
        self.meta: Json = {}
        self.update(meta, subtitle, images, row)

    def update(self, meta: Json, subtitle: str, images: ImageLoader, row: ScrollBody) -> None:
        self.meta = {**self.meta, **meta}
        meta = self.meta
        name = title(meta)
        art = picture(140, 210)
        fallback = label(name)
        fallback.set_justify(Gtk.Justification.CENTER)
        fallback.set_xalign(0.5)
        fallback.set_ellipsize(Pango.EllipsizeMode.END)
        fallback.set_max_width_chars(12)
        frame = Gtk.Overlay(child=Gtk.Box(width_request=140, height_request=210))
        frame.add_overlay(art)
        frame.add_overlay(fallback)
        art.connect("notify::paintable", lambda *_: fallback.set_visible(art.get_paintable() is None))
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{name} {subtitle}".strip()])
        if subtitle:
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            body.append(frame)
            caption = label(subtitle)
            caption.set_ellipsize(Pango.EllipsizeMode.END)
            caption.set_max_width_chars(12)
            body.append(caption)
            self.set_child(body)
        else:
            self.set_child(frame)
        if string(meta.get("poster")):
            row.when_visible(art, lambda: images.show(art, meta["poster"], 280, 420))


def episode_code(video_id: str) -> str:
    """"tt123:5:20" → "S5 E20"; empty for movies."""
    parts = video_id.split(":")
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        return f"S{int(parts[1])} E{int(parts[2])}"
    return ""


class WideCard(PosterCard):
    """16:9 Continue Watching card: backdrop, badge, title, episode and a progress bar."""

    WIDTH, HEIGHT = 320, 180

    def __init__(self, meta: Json, images: ImageLoader, row: ScrollBody, *,
                 progress: object) -> None:
        Gtk.Button.__init__(self)
        self.add_css_class("poster")
        self.add_css_class("wide-card")
        self.meta = {}
        self.progress = progress
        self.update(meta, "", images, row)

    def update(self, meta: Json, subtitle: str, images: ImageLoader, row: ScrollBody) -> None:
        self.meta = {**self.meta, **meta}
        meta = self.meta
        item = self.progress
        name = title(meta)
        frame = Gtk.Overlay(child=Gtk.Box(width_request=self.WIDTH, height_request=self.HEIGHT))
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        art = picture(self.WIDTH, self.HEIGHT)
        frame.add_overlay(art)
        shade = Gtk.Box(can_target=False)
        shade.add_css_class("wide-shade")
        frame.add_overlay(shade)
        badge = Gtk.Label(label="Resume", halign=Gtk.Align.END, valign=Gtk.Align.START,
                          margin_top=8, margin_end=8)
        badge.add_css_class("card-badge")
        frame.add_overlay(badge)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.END,
                       margin_start=12, margin_end=12, margin_bottom=14)
        code = episode_code(getattr(item, "video_id", ""))
        if code:
            line = label(code, "wide-code")
            text.append(line)
        heading = label(name, "wide-title")
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_wrap(False)
        text.append(heading)
        frame.add_overlay(text)
        position = getattr(item, "position_s", 0) or 0
        duration = getattr(item, "duration_s", 0) or 0
        if duration > 0:
            bar = Gtk.ProgressBar(valign=Gtk.Align.END, fraction=min(1.0, position / duration))
            bar.add_css_class("wide-progress")
            frame.add_overlay(bar)
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{name} {code} Resume".strip()])
        self.set_child(frame)
        url = string(meta.get("background")) or string(meta.get("poster"))
        if url:
            row.when_visible(art, lambda: images.show(art, url, 2 * self.WIDTH, 2 * self.HEIGHT))


@dataclass
class Row:
    box: Gtk.Box
    items: Gtk.Box
    scroll: ScrollBody
    buttons: list[Gtk.Button]
    status: Gtk.Label
    placeholder: Gtk.Box

    def clear(self) -> None:
        while child := self.items.get_first_child():
            self.items.remove(child)
        self.buttons.clear()

    def append(self, button: Gtk.Button) -> None:
        self.items.append(button)
        self.buttons.append(button)

    def loading(self, text: str) -> None:
        self.message(text)
        self.placeholder.set_visible(True)

    def message(self, text: str) -> None:
        self.placeholder.set_visible(False)
        self.status.set_label(text)
        self.status.set_visible(bool(text))


def make_row(name: str, parent: Gtk.Box) -> Row:
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    box.append(label(name, "row-title"))
    status = label("")
    box.append(status)
    placeholder = skeleton(posters=True)
    placeholder.set_visible(False)
    box.append(placeholder)
    items = Gtk.Box(spacing=12, margin_start=5, margin_end=5, margin_top=5, margin_bottom=5)
    scroll = ScrollBody(items, horizontal=True)
    box.append(scroll)
    parent.append(box)
    return Row(box, items, scroll, [], status, placeholder)
