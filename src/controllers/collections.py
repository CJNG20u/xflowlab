"""Profile collection menus and mutations, using the existing TV dialogs."""
from __future__ import annotations

import json

from gi.repository import Gtk

from .. import layout, parental
from ..db import MediaCollection, ProfileData
from ..views.common import PosterCard, ScrollBody, title
from ..views.profiles import name_editor
from ..views.tv import dialog_button, menu_list


class CollectionsController:
    def show_collection(self, collection: MediaCollection | None) -> None:
        if self.library is not None:
            self.library.select_collection(collection)
            if self.section() != "Library":
                self.open_section("Library")

    def collection_menu(self, anchor: Gtk.Button, buttons: list[Gtk.Button], heading: str) -> None:
        scroll = ScrollBody(menu_list(buttons))
        scroll.set_max_content_height(layout.current.px(500))
        scroll.set_propagate_natural_height(True)
        scroll.viewport.set_scroll_to_focus(True)
        self.show_popover(anchor, scroll, buttons[0], title=heading)

    def choose_library_list(self, anchor: Gtk.Button) -> None:
        profile, library = self.active_profile, self.library
        if profile is None or library is None:
            return

        def loaded(collections: list[MediaCollection]) -> None:
            def select(collection: MediaCollection | None) -> None:
                self.close_popover()
                self.show_collection(collection)

            buttons = [dialog_button("Library", lambda: select(None), menu=True)]
            buttons.extend(dialog_button(collection.name, lambda item=collection: select(item),
                                         menu=True) for collection in collections)
            buttons.append(dialog_button("New collection", lambda: self.edit_collection(anchor),
                                         menu=True))
            self.collection_menu(anchor, buttons, "Choose a list")

        self.submit_browse(profile, lambda: self.library is library
                           and self.section() == "Library" and anchor.has_focus(),
                           profile.list_collections, loaded, self.notify)

    def edit_collection(self, anchor: Gtk.Button, collection: MediaCollection | None = None) -> None:
        profile = self.active_profile
        if profile is None:
            return

        def save(text: str) -> None:
            def store() -> MediaCollection:
                return (profile.create_collection(text) if collection is None
                        else profile.rename_collection(collection.id, text))

            def saved(updated: MediaCollection) -> None:
                if self.active_profile is profile:
                    self.close_popover()
                    self.show_collection(updated)
                    self.refresh_collection_views(library=False)

            self.run_db(store, saved)

        body, focus = name_editor(collection.name if collection else "", save,
                                  placeholder="Collection name")
        self.show_popover(anchor, body, focus,
                          title="Rename collection" if collection else "New collection")

    def manage_library_collection(self, anchor: Gtk.Button, collection: MediaCollection) -> None:
        profile = self.active_profile
        if profile is None or collection.favorite:
            return

        def delete() -> None:
            self.close_popover()

            def deleted(_: None) -> None:
                if self.active_profile is profile:
                    self.show_collection(None)
                    self.refresh_collection_views(library=False)

            self.run_db(lambda: profile.delete_collection(collection.id), deleted)

        rename = dialog_button("Rename", lambda: self.edit_collection(anchor, collection), menu=True)
        remove = dialog_button("Delete", lambda: self.confirm(
            anchor, f"Delete {collection.name}?", "Delete", delete,
            detail="Titles, progress and watched marks will stay in your profile."),
            destructive=True, menu=True)
        self.show_popover(anchor, menu_list([rename, remove]), rename, title=collection.name)

    def collection_actions(self, card: PosterCard, profile: ProfileData,
                           collections: list[MediaCollection], members: set[int]
                           ) -> list[Gtk.Button]:
        type_, item_id = card.meta["type"], card.meta["id"]
        if type_ not in ("movie", "series") or not parental.visible(card.meta):
            return []
        meta = dict(card.meta)

        def toggle(collection: MediaCollection) -> None:
            self.close_popover()
            removing = collection.id in members

            def store() -> None:
                if removing:
                    profile.delete_collection_item(collection.id, type_, item_id)
                else:
                    profile.put_collection_item(collection.id, type_, item_id, json.dumps(meta))

            def saved(_: None) -> None:
                if self.active_profile is profile:
                    self.refresh_collection_views()
                    self.notify(f"Removed from {collection.name}" if removing
                                else f"Added to {collection.name}")

            self.run_db(store, saved)

        def button(collection: MediaCollection) -> Gtk.Button:
            action = "Remove from" if collection.id in members else "Add to"
            return dialog_button(f"{action} {collection.name}", lambda: toggle(collection),
                                 menu=True)

        def choose() -> None:
            options = [button(collection) for collection in collections if not collection.favorite]
            self.collection_menu(card, options, title(card.meta))

        actions = [button(collection) for collection in collections if collection.favorite]
        if any(not collection.favorite for collection in collections):
            actions.append(dialog_button("Collections…", choose, menu=True))
        return actions

    def refresh_collection_views(self, *, library: bool = True) -> None:
        if library and self.library is not None:
            self.library.dirty = True
            if self.section() == "Library":
                self.library.load()
        if self.home is not None:
            self.home.load_collection_rows()
