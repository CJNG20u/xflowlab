"""Saved-title mutations, poster actions and local progress row refresh."""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import replace
from datetime import datetime, timezone

from gi.repository import GLib

from ..addons import Json
from ..db import Addon, MediaCollection, Progress
from ..trakt import list_progress
from ..views.common import PosterCard, title
from ..views.tv import dialog_button, menu_list

log = logging.getLogger("src.window")


class LibraryController:
    def refresh_continue_watching(self) -> None:
        profile, home = self.active_profile, self.home
        if profile is None or home is None:
            return

        def refresh(future: Future[tuple[list[Addon], list[Progress]]]) -> bool:
            if self.closed or self.active_profile is not profile or self.home is not home:
                return GLib.SOURCE_REMOVE
            try:
                addons, progress = future.result()
            except Exception:
                log.exception("Could not refresh Continue Watching")
                return GLib.SOURCE_REMOVE
            previous = self.last_focus.get("Home")
            previous_key = ((previous.meta["type"], previous.meta["id"])
                            if isinstance(previous, PosterCard)
                            and previous in home.continue_row.buttons else None)
            home.update_continue(addons, progress)
            home.update_up_next(addons, progress)
            home.update_upcoming(addons, progress)
            if previous_key is not None:
                replacement = next((card for card in home.continue_row.buttons
                                    if isinstance(card, PosterCard)
                                    and (card.meta["type"], card.meta["id"]) == previous_key), None)
                if replacement is not None:
                    self.last_focus["Home"] = replacement
                    if self.section() == "Home":
                        self.restore_focus()
            return GLib.SOURCE_REMOVE

        job = self.worker.submit(lambda: (profile.list_addons(), list_progress(profile)))
        job.add_done_callback(lambda future: GLib.idle_add(refresh, future))

    def set_library(self, meta: Json, saved: bool, done: Callable[[bool], None],
                    failed: Callable[[str], None]) -> None:
        profile = self.active_profile
        if profile is None:
            return
        type_, item_id = meta["type"], meta["id"]

        def change() -> bool:
            if saved:
                profile.put_library(type_, item_id, json.dumps(meta))
            else:
                profile.delete_library(type_, item_id)
            return saved

        def changed(added: bool) -> None:
            if self.library is not None:
                self.library.dirty = True
                if self.section() == "Library":
                    self.library.load()
            done(added)

        self.submit_browse(profile, lambda: True, change, changed, failed)

    def context_menu(self, card: PosterCard) -> None:
        profile = self.active_profile
        home = self.home
        origin = self.section()
        if profile is None or home is None or origin not in ("Home", "Search", "Library", "Discover"):
            return
        type_, item_id = card.meta["type"], card.meta["id"]

        def current() -> bool:
            return (self.home is home and self.section() == origin
                    and self.get_focus() is card)

        def status() -> tuple[bool, Progress | None, list[MediaCollection], set[int]]:
            saved = any((item.type, item.meta_id) == (type_, item_id)
                        for item in profile.list_library())
            item = next((item for item in list_progress(profile)
                         if (item.type, item.meta_id) == (type_, item_id)
                         and not item.watched and item.position_s > 0), None)
            return saved, item, profile.list_collections(), profile.title_collections(type_, item_id)

        def show(result: tuple[bool, Progress | None, list[MediaCollection], set[int]]) -> None:
            saved, item, collections, members = result

            def toggle() -> None:
                self.close_popover()
                self.set_library(card.meta, not saved, lambda added: self.notify(
                    "Added to Library" if added else "Removed from Library"), self.notify)

            def mark() -> None:
                self.close_popover()
                video_id = item.video_id if item is not None else ""
                position = item.position_s if item is not None else 0
                duration = item.duration_s if item is not None else 0
                progress = Progress(type_, item_id, video_id, max(position, duration),
                                    duration, True, datetime.now(timezone.utc).isoformat())

                def push() -> bool:
                    if not self.closed:
                        self.trakt.mark(profile, progress)
                        self.simkl_mark(profile, progress)
                    return GLib.SOURCE_REMOVE

                def change() -> tuple[list[Addon], list[Progress]]:
                    profile.put_progress(progress)
                    GLib.idle_add(push)
                    return profile.list_addons(), list_progress(profile)

                def done(result: tuple[list[Addon], list[Progress]]) -> None:
                    home.update_continue(*result)
                    self.notify("Marked watched")

                self.submit_browse(profile, lambda: self.home is home, change, done, self.notify)

            first = dialog_button("Remove from Library" if saved else "Add to Library", toggle,
                                  menu=True)
            items = [first, *self.collection_actions(card, profile, collections, members)]
            # A series poster can mark the episode currently being resumed.
            if type_ != "series" or item is not None:
                items.append(dialog_button("Mark watched", mark, menu=True))
            if item is not None and getattr(card, "progress", None) is not None:
                def forget() -> None:
                    self.close_popover()
                    cleared = replace(item, position_s=0,
                                      updated_at=datetime.now(timezone.utc).isoformat())

                    def change() -> tuple[list[Addon], list[Progress]]:
                        profile.put_progress(cleared)
                        return profile.list_addons(), list_progress(profile)

                    def done(result: tuple[list[Addon], list[Progress]]) -> None:
                        home.update_continue(*result)
                        self.notify("Removed from Continue Watching")

                    self.submit_browse(profile, lambda: self.home is home, change, done,
                                       self.notify)

                items.append(dialog_button("Remove from Continue Watching", forget, menu=True))
            self.show_popover(card, menu_list(items), first, title=title(card.meta))

        self.submit_browse(profile, current, status, show, self.notify)
