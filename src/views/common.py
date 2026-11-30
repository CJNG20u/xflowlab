"""Shared remote browsing widgets."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import gi

from .. import layout
from ..addons import Json
from ..images import ImageLoader

gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402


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


_running: dict[int, Adw.TimedAnimation] = {}


def animate(widget: Gtk.Widget, start: float, end: float, apply: Callable[[float], None], *,
            duration: int = layout.SCROLL_MS, key: object = None) -> None:
    """Ease ``apply`` from ``start`` to ``end`` (ease-out cubic); instant with Reduce motion.

    A new animation for the same ``key`` replaces the running one, so holding a direction key
    keeps gliding instead of queueing jumps.
    """
    ident = id(key if key is not None else widget)
    previous = _running.pop(ident, None)
    if previous is not None:
        previous.pause()
    if not layout.animations or abs(end - start) < 1 or not widget.get_mapped():
        apply(end)
        return
    target = Adw.CallbackAnimationTarget.new(apply)
    animation = Adw.TimedAnimation.new(widget, start, end, duration, target)
    animation.set_easing(Adw.Easing.EASE_OUT_CUBIC)
    animation.connect("done", lambda *_: _running.pop(ident, None))
    _running[ident] = animation
    animation.play()


def scroll_to(adjustment: Gtk.Adjustment, value: float, widget: Gtk.Widget) -> None:
    limit = max(adjustment.get_lower(), adjustment.get_upper() - adjustment.get_page_size())
    value = max(adjustment.get_lower(), min(value, limit))
    animate(widget, adjustment.get_value(), value, adjustment.set_value, key=adjustment)


def restart_animation(widget: Gtk.Widget, css_class: str) -> None:
    """Replay a CSS keyframe animation (page / hero fade-in) by re-adding its class."""
    if not layout.animations:
        return
    widget.remove_css_class(css_class)

    def add() -> bool:
        widget.add_css_class(css_class)
        return GLib.SOURCE_REMOVE

    GLib.idle_add(add)


def reveal_focus(widget: Gtk.Widget) -> None:
    """Glide every scrolling container around ``widget`` so it is fully visible."""
    parent = widget.get_parent()
    while parent is not None:
        if isinstance(parent, ScrollBody) and parent.follow_focus:
            parent.reveal(widget)
        parent = parent.get_parent()


class ScrollBody(Gtk.ScrolledWindow):
    """Scroll focused controls into view and schedule work as widgets become visible."""

    def __init__(self, body: Gtk.Widget, *, horizontal: bool = False,
                 follow_focus: bool = True) -> None:
        # EXTERNAL: scrollable by focus/code, but no scrollbar is ever drawn (TV, not desktop).
        super().__init__(
            hexpand=True,
            vexpand=not horizontal,
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL if horizontal else Gtk.PolicyType.NEVER,
            vscrollbar_policy=Gtk.PolicyType.NEVER if horizontal else Gtk.PolicyType.EXTERNAL,
        )
        # Focus scrolling is done by reveal() (smooth), not by the viewport's instant jump.
        self.viewport = Gtk.Viewport(child=body, scroll_to_focus=False)
        self.follow_focus = follow_focus
        self.horizontal = horizontal
        self.body = body
        self.set_child(self.viewport)
        self._pending: list[tuple[Gtk.Widget, Callable[[], None]]] = []
        self._checked_at = 0

    def reveal(self, widget: Gtk.Widget) -> None:
        """Scroll (smoothly) just enough that ``widget`` and some room around it are visible."""
        ok, bounds = widget.compute_bounds(self.body)
        if not ok:
            return
        size = layout.current
        margin = size.px(size.focus_pad) * 2
        if self.horizontal:
            adjustment = self.get_hadjustment()
            start, length = bounds.get_x(), bounds.get_width()
        else:
            adjustment = self.get_vadjustment()
            start, length = bounds.get_y(), bounds.get_height()
        value, page = adjustment.get_value(), adjustment.get_page_size()
        if start - margin < value:
            scroll_to(adjustment, start - margin, self)
        elif start + length + margin > value + page:
            scroll_to(adjustment, start + length + margin - page, self)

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


def card_frame(width: int, height: int) -> tuple[Gtk.Overlay, Gtk.Picture]:
    """Rounded, clipped artwork box of a fixed size; the picture never changes its size."""
    frame = Gtk.Overlay(child=Gtk.Box(width_request=width, height_request=height),
                        halign=Gtk.Align.START)
    frame.add_css_class("card-art")
    frame.set_overflow(Gtk.Overflow.HIDDEN)
    art = picture(width, height)
    frame.add_overlay(art)
    return frame, art


class PosterCard(Gtk.Button):
    """Portrait 2:3 poster. The title shows only while the artwork is missing."""

    def __init__(self, meta: Json, images: ImageLoader, row: ScrollBody,
                 *, subtitle: str = "") -> None:
        super().__init__()
        self.add_css_class("poster")
        self.meta: Json = {}
        self.update(meta, subtitle, images, row)

    def update(self, meta: Json, subtitle: str, images: ImageLoader, row: ScrollBody) -> None:
        self.meta = {**self.meta, **meta}
        meta = self.meta
        size = layout.current
        width, height = size.px(size.poster_width), size.px(size.poster_height)
        name = title(meta)
        frame, art = card_frame(width, height)
        fallback = label(name)
        fallback.set_justify(Gtk.Justification.CENTER)
        fallback.set_xalign(0.5)
        fallback.set_ellipsize(Pango.EllipsizeMode.END)
        fallback.set_lines(3)
        fallback.set_max_width_chars(12)
        frame.add_overlay(fallback)
        art.connect("notify::paintable", lambda *_: fallback.set_visible(art.get_paintable() is None))
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{name} {subtitle}".strip()])
        if subtitle:
            body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(8))
            body.append(frame)
            caption = label(subtitle, "card-subtitle")
            caption.set_ellipsize(Pango.EllipsizeMode.END)
            caption.set_wrap(False)
            caption.set_size_request(width, -1)
            body.append(caption)
            self.set_child(body)
        else:
            self.set_child(frame)
        if string(meta.get("poster")):
            row.when_visible(art, lambda: images.show(art, meta["poster"], 2 * width, 2 * height))


class SeeAllCard(Gtk.Button):
    """Last card of a catalog row: opens the full catalog in Discover."""

    def __init__(self) -> None:
        super().__init__()
        self.add_css_class("poster")
        size = layout.current
        frame = Gtk.Overlay(child=Gtk.Box(width_request=size.px(size.poster_width),
                                          height_request=size.px(size.poster_height)))
        frame.add_css_class("card-art")
        frame.add_css_class("see-all-card")
        frame.add_overlay(Gtk.Label(label="See All ›", halign=Gtk.Align.CENTER,
                                    valign=Gtk.Align.CENTER))
        self.set_child(frame)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["See All"])


def episode_code(video_id: str) -> str:
    """"tt123:5:20" → "S5 E20"; empty for movies."""
    parts = video_id.split(":")
    if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
        return f"S{int(parts[1])} E{int(parts[2])}"
    return ""


class WideCard(PosterCard):
    """16:9 Continue Watching card: artwork with a thin progress line, title and S/E below."""

    def __init__(self, meta: Json, images: ImageLoader, row: ScrollBody, *,
                 progress: object, note: str = "") -> None:
        Gtk.Button.__init__(self)
        self.add_css_class("poster")
        self.add_css_class("wide-card")
        self.meta = {}
        self.progress = progress
        self.note = note  # e.g. the air date on Upcoming Episodes
        self.update(meta, "", images, row)

    def update(self, meta: Json, subtitle: str, images: ImageLoader, row: ScrollBody) -> None:
        self.meta = {**self.meta, **meta}
        meta = self.meta
        item = self.progress
        size = layout.current
        width, height = size.px(size.wide_width), size.px(size.wide_height)
        name = title(meta)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(8))
        frame, art = card_frame(width, height)
        position = getattr(item, "position_s", 0) or 0
        duration = getattr(item, "duration_s", 0) or 0
        if duration > 0:
            bar = Gtk.ProgressBar(valign=Gtk.Align.END, fraction=min(1.0, position / duration),
                                  margin_start=size.px(12), margin_end=size.px(12),
                                  margin_bottom=size.px(12))
            bar.add_css_class("card-progress")
            frame.add_overlay(bar)
        body.append(frame)
        heading = label(name, "card-title")
        heading.set_ellipsize(Pango.EllipsizeMode.END)
        heading.set_wrap(False)
        heading.set_size_request(width, -1)
        body.append(heading)
        code = episode_code(getattr(item, "video_id", ""))
        line = " · ".join(part for part in (code.replace(" ", ":"), self.note) if part)
        if line:
            body.append(label(line, "card-subtitle"))
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{name} {code} Resume".strip()])
        self.set_child(body)
        url = string(meta.get("background")) or string(meta.get("poster"))
        if url:
            row.when_visible(art, lambda: images.show(art, url, 2 * width, 2 * height))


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
    size = layout.current
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=size.px(4))
    heading = label(name, "row-title")
    heading.set_margin_start(size.px(size.focus_pad))
    box.append(heading)
    status = label("")
    box.append(status)
    placeholder = skeleton(posters=True)
    placeholder.set_visible(False)
    box.append(placeholder)
    # Padding on every side leaves room for the focus ring and the 1.04 zoom of the first/last card.
    pad = size.px(size.focus_pad)
    items = Gtk.Box(spacing=size.px(size.card_spacing), margin_start=pad, margin_end=pad * 6,
                    margin_top=pad, margin_bottom=pad)
    scroll = ScrollBody(items, horizontal=True)
    box.append(scroll)
    parent.append(box)
    return Row(box, items, scroll, [], status, placeholder)
