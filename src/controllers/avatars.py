"""Remote profile avatar selection and the local picture picker."""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from gi.repository import GLib, Gtk

from .. import layout, parental
from ..db import Profile
from ..profile_avatars import BUILTINS, import_picture, recent_pictures
from ..views.profiles import avatar, name_editor
from ..views.tv import dialog_button, scroll_menu


class AvatarController:
    def choose_avatar(self, anchor: Gtk.Button, profile: Profile) -> None:
        active = self.active_profile
        if active is None:
            return
        if active.profile_id == profile.id:
            self.show_avatar_picker(anchor, profile)
            return
        target = self.database.for_profile(profile.id)

        def ready(lock: parental.Lock) -> None:
            def open_picker() -> None:
                if self.active_profile is active and self.section() == "Profiles":
                    self.show_avatar_picker(anchor, profile)

            if lock.pin:
                self.ask_pin(anchor, f"{profile.name}'s PIN", lock.pin, open_picker)
            else:
                open_picker()

        self.submit_browse(active, lambda: self.section() == "Profiles",
                           lambda: parental.Lock.load(target.get_setting(parental.SETTING)),
                           ready, self.notify)

    def show_avatar_picker(self, anchor: Gtk.Button, profile: Profile) -> None:
        size = layout.current
        grid = Gtk.Grid(column_spacing=size.px(12), row_spacing=size.px(12),
                        column_homogeneous=True)
        options = [("", "Initial"), *((key, name) for key, name in BUILTINS.items()
                                       if key in self.avatar_assets)]
        focus = None
        for index, (value, name) in enumerate(options):
            button = avatar(replace(profile, avatar=value), assets=self.avatar_assets, label=name)
            button.connect("clicked", lambda _, value=value: self.store_avatar(anchor, profile, value))
            if profile.avatar == value:
                button.add_css_class("selected")
                focus = button
            grid.attach(button, index % 3, index // 3, 1, 1)
        custom = dialog_button("Import picture…", lambda: self.pick_avatar_picture(anchor, profile))
        grid.attach(custom, 0, (len(options) + 2) // 3, 3, 1)
        self.show_popover(anchor, grid, focus or custom, title=f"{profile.name}'s avatar")

    def pick_avatar_picture(self, anchor: Gtk.Button, profile: Profile) -> None:
        active = self.active_profile
        picker = self.popover
        if active is None or picker is None:
            return

        def read() -> list[Path]:
            directories = [Path.home() / "Pictures", Path.home() / "Downloads"]
            for folder in (GLib.UserDirectory.DIRECTORY_PICTURES, GLib.UserDirectory.DIRECTORY_DOWNLOAD):
                if path := GLib.get_user_special_dir(folder):
                    directories.append(Path(path))
            return recent_pictures(tuple(dict.fromkeys(directories)))

        def loaded(paths: list[Path]) -> None:
            manual = dialog_button("Enter file path…",
                                   lambda: self.avatar_path_dialog(anchor, profile), menu=True)
            buttons = [manual]
            buttons.extend(dialog_button(path.name,
                           lambda path=path: self.store_avatar(anchor, profile, path), menu=True)
                           for path in paths)
            self.show_popover(anchor, scroll_menu(buttons), manual, title="Import picture",
                              message="Choose a JPEG, PNG or WebP from Pictures or Downloads.")

        self.submit_browse(active, lambda: self.section() == "Profiles" and self.popover is picker,
                           read, loaded, self.notify)

    def avatar_path_dialog(self, anchor: Gtk.Button, profile: Profile) -> None:
        def selected(text: str) -> None:
            if text.strip():
                self.store_avatar(anchor, profile, Path(text.strip()).expanduser())

        body, focus = name_editor("", selected, placeholder="Absolute path to an image",
                                  symbols="/.~_-", max_length=400)
        self.show_popover(anchor, body, focus, title="Import a local picture")

    def store_avatar(self, anchor: Gtk.Button, profile: Profile, selection: str | Path) -> None:
        active = self.active_profile
        if active is None:
            return

        def store() -> list[Profile]:
            value = import_picture(selection) if isinstance(selection, Path) else selection
            self.database.set_profile_avatar(profile.id, value)
            return self.database.list_profiles()

        def saved(profiles: list[Profile]) -> None:
            if self.active_profile is not active or self.section() != "Profiles":
                return
            self.close_popover()
            self.refresh_profiles(profiles)
            selected = next((index for index, item in enumerate(profiles, 1)
                             if item.id == profile.id), 0)
            self.cards["Profiles"][selected].grab_focus()

        self.run_db(store, saved)
