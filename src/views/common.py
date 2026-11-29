"""Shared remote browsing widgets."""
from __future__ import annotations

from collections.abc import Callable

from ..addons import Json
from ..images import ImageLoader
from gi.repository import Gdk, Gtk, Pango  # noqa: E402


def label(value: str, css: str = "") -> Gtk.Label:
    widget = Gtk.Label(label=value, xalign=0, wrap=True)
    if css:
        widget.add_css_class(css)
    return widget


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
