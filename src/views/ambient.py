"""Ambient screen: a slow backdrop slideshow (dimmed) or a black screen, with an optional clock.

It sits on top of the whole window, takes no focus and no clicks, and any remote button
dismisses it (the window consumes that press, so nothing underneath changes). Timers are slow
(one picture every 20 s, the clock once a minute) to keep CPU and GPU use near zero.
"""
from __future__ import annotations

import random
from datetime import datetime

from gi.repository import GLib, Gtk

from .. import layout
from ..ambient_prefs import CLOCK_MOVE_S, SLIDE_S, AmbientPrefs, clock_position
from ..images import ImageLoader
from .common import picture


class AmbientScreen(Gtk.Overlay):
    def __init__(self, images: ImageLoader) -> None:
        super().__init__(can_target=False, can_focus=False, visible=False,
                         hexpand=True, vexpand=True)
        self.add_css_class("ambient")
        self.images = images
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                               transition_duration=1500, hexpand=True, vexpand=True)
        self.pictures = [picture(-1, -1), picture(-1, -1)]
        for index, art in enumerate(self.pictures):
            self.stack.add_named(art, str(index))
        self.set_child(self.stack)
        self.shade = Gtk.Box(hexpand=True, vexpand=True, css_classes=["ambient-shade"])
        self.add_overlay(self.shade)
        self.clock = Gtk.Label(halign=Gtk.Align.START, css_classes=["ambient-clock"])
        self.caption = Gtk.Label(halign=Gtk.Align.START, wrap=True, max_width_chars=36,
                                 visible=False, css_classes=["section-title"])
        self.readout = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                               halign=Gtk.Align.START, valign=Gtk.Align.START)
        self.readout.append(self.clock)
        self.readout.append(self.caption)
        self.add_overlay(self.readout)
        self.prefs = AmbientPrefs()
        self.artwork: list[str] = []
        self.slide_timer = self.clock_timer = 0
        self.index = 0
        self.generation = 0

    @property
    def active(self) -> bool:
        return self.get_visible()

    def start(self, prefs: AmbientPrefs, artwork: list[str], *, caption: str = "") -> None:
        self.stop()
        self.prefs = prefs
        self.caption.set_label(caption)
        self.caption.set_visible(bool(caption))
        self.artwork = list(dict.fromkeys(url for url in artwork if url))
        random.shuffle(self.artwork)
        slideshow = prefs.mode == "Artwork" and bool(self.artwork)
        self.stack.set_visible(slideshow)
        self.shade.set_visible(slideshow and prefs.dim)
        if slideshow:
            self.next_slide()
            if len(self.artwork) > 1:
                self.slide_timer = GLib.timeout_add_seconds(SLIDE_S, self.next_slide)
        self.clock.set_visible(prefs.clock)
        if prefs.clock:
            self.tick()
            self.clock_timer = GLib.timeout_add_seconds(CLOCK_MOVE_S, self.tick)
        self.set_visible(True)

    def stop(self) -> None:
        self.generation += 1
        for name in ("slide_timer", "clock_timer"):
            source = getattr(self, name)
            if source:
                GLib.source_remove(source)
                setattr(self, name, 0)
        self.set_visible(False)

    def next_slide(self) -> bool:
        if not self.artwork:
            return GLib.SOURCE_REMOVE
        url = self.artwork[self.index % len(self.artwork)]
        self.index += 1
        target = self.pictures[self.index % 2]
        size = layout.current

        generation = self.generation

        def ready() -> None:
            self.stack.set_visible_child(target)

        self.images.show(target, url, size.px(1920), size.px(1080),
                         current=lambda: generation == self.generation, ready=ready)
        return GLib.SOURCE_CONTINUE

    def tick(self) -> bool:
        now = datetime.now()
        self.clock.set_label(now.strftime("%H:%M"))
        if self.prefs.mode == "Black" or self.caption.get_visible():
            # Walk the clock around the screen so nothing stays lit in one place.
            width, height = self.get_width() or 1920, self.get_height() or 1080
            box = (self.readout.get_width() or 300, self.readout.get_height() or 120)
            x, y = clock_position(now.hour * 60 + now.minute, width, height, box)
            self.readout.set_margin_start(x)
            self.readout.set_margin_top(y)
        else:
            size = layout.current
            self.readout.set_margin_start(size.px(80))
            self.readout.set_margin_top(size.px(60))
        return GLib.SOURCE_CONTINUE
