"""Page navigation, focus restoration and shared remote actions."""
from __future__ import annotations

import time

from gi.repository import Adw, GLib, Gtk

from .. import layout
from ..navigation import Back, next_index
from ..remote_input import Action
from ..views.common import PosterCard, restart_animation, reveal_focus
from ..views.profiles import grid_index
from ..views.rail import DESTINATIONS
from ..views.text_input import TextEntry
from ..views.tv import ModalPanel, TextDialog
from ..views.music import MusicView

PANEL_PAGES = ("Settings", "Addons", "Profiles", "Home rows", "Subtitles", "Trakt")
DIRECTIONS = {Action.DPAD_UP: "up", Action.DPAD_DOWN: "down",
              Action.DPAD_LEFT: "left", Action.DPAD_RIGHT: "right"}
GTK_DIRECTIONS = {"up": Gtk.DirectionType.UP, "down": Gtk.DirectionType.DOWN,
                  "left": Gtk.DirectionType.LEFT, "right": Gtk.DirectionType.RIGHT}


class NavigationController:
    def page_focus(self) -> Gtk.Widget | None:
        focus = self.get_focus()
        if self.section() == "Search" and self.search is not None and focus is not None:
            if focus.is_ancestor(self.search.entry):
                return self.search.entry
        return focus

    def focus_rows(self, section: str) -> list[list[Gtk.Widget]]:
        if section == "Music" or section.startswith("Music · "):
            child = self.nav.get_visible_page().get_child()
            return child.focus_rows() if isinstance(child, MusicView) else []
        if section == "Home" and self.home is not None:
            return self.home.focus_rows()
        if section == "Search" and self.search is not None:
            return self.search.focus_rows()
        if section == "Music" and self.music_available():
            self.prepare_music_home()
        if section == "Library" and self.library is not None:
            return self.library.focus_rows()
        if section == "Discover" and self.discover is not None:
            return self.discover.focus_rows()
        if section == "Addons":
            return self.addon_rows
        if section == "Settings":
            hub = self.settings_hub
            return [hub.categories, hub.rows.get(hub.stack.get_visible_child_name(), [])]
        if section == "Details" and self.details is not None:
            return self.details.focus_rows()
        if section == "Person" and self.person is not None:
            return self.person.focus_rows()
        if section == "Streams" and self.streams is not None:
            return self.streams.focus_rows()
        cards = self.cards.get(section, [])
        return [cards] if cards else []

    def content_ready(self, section: str) -> None:
        if self.section() != section:
            return
        focus = self.page_focus()
        if focus in self.rail.buttons.values() and (section != "Home" or section in self.last_focus):
            return
        if not any(focus in row and focus.is_sensitive() for row in self.focus_rows(section)):
            self.restore_focus()

    def push_page(self, page: Adw.NavigationPage, *, replacing: tuple[str, ...]) -> None:
        """Push a page; an older copy of the same kind (a tag can only be used once) and the
        pages above it are dropped, so Back returns to where that chain started."""
        stack = self.nav.get_navigation_stack()
        pages = [stack.get_item(index) for index in range(stack.get_n_items())]
        first = next((index for index, item in enumerate(pages)
                      if item.get_tag() in replacing), None)
        if first is None:
            self.nav.push(page)
        else:
            self.nav.replace([*pages[:first], page])

    def section(self) -> str:
        return self.nav.get_visible_page().get_tag()

    def remember_focus(self, *_args: object) -> None:
        focus = self.page_focus()
        page = self.nav.get_visible_page()
        self.rail.set_expanded(focus in self.rail.buttons.values() and self.rail.get_visible())
        if (focus is not None and page is not None and self.popover is None
                and focus.is_ancestor(page)):
            self.last_focus[self.section()] = focus
            reveal_focus(focus)
            if self.section() == "Settings":
                category = self.settings_hub.category_of(focus)
                if category is not None:
                    self.settings_hub.show(category)
                self.settings_hub.remember(focus)
            if self.section() == "Home" and self.home is not None:
                self.home.follow_focus(focus)
                if isinstance(focus, PosterCard):
                    self.home.preview(focus.meta)

    def restore_focus(self) -> None:
        if isinstance(self.popover, ModalPanel):
            return
        name = self.section()
        previous = self.last_focus.get(name)
        if name == "Playback" and self.playback is not None:
            self.playback.grab_focus()
            return
        if name == "Settings":
            pane = self.settings_hub.pane_of(previous)
            if pane is not None:
                self.settings_hub.show(pane)
        candidates = [widget for row in self.focus_rows(name) for widget in row
                      if widget.get_visible() and widget.is_sensitive()]
        if previous in candidates and previous.grab_focus():
            return
        for widget in candidates:
            if widget is not previous and widget.grab_focus():
                return
        if self.rail.get_visible():
            self.rail_button(name).grab_focus()

    def on_page(self, *_args: object) -> None:
        self.reset_exit()
        section = self.section()
        page = self.nav.get_visible_page()
        if page is not None and page.get_child() is not None and section != "Playback":
            restart_animation(page.get_child(), "page-enter")
        if section != "Trakt":
            self.trakt.cancel_sign_in()
        if section != "Playback" and self.playback is not None:
            self.stop_playback()
        self.stage_frame.set_visible(section == "Home" and bool(self.stage_url)
                                     and self.stage_stack.get_visible_child() is not None)
        size = layout.current
        # Root pages leave room for the rail; nested pages use a smaller margin; video is edge
        # to edge.
        self.nav.set_margin_start(0 if section == "Playback" or section in PANEL_PAGES else
                                  size.px(size.content_start) - size.px(size.focus_pad)
                                  if section in DESTINATIONS else size.px(64))
        show_rail = (self.active_profile is not None and section in DESTINATIONS
                     and section not in PANEL_PAGES)
        self.rail.set_visible(show_rail)
        self.rail.set_active(section)
        if not show_rail:
            self.rail.set_expanded(False)
        if section not in ("Streams", "Playback"):
            if self.auto_pick is not None:
                self.auto_pick.cancel()
                self.auto_pick = None
            self.pending_playback = None
            self.streams = None
            self.last_focus.pop("Streams", None)
        if section not in ("Details", "Streams", "Playback", "Person"):
            self.clear_details_jobs()
            self.details = None
            self.last_focus.pop("Details", None)
        if section not in ("Person", "Details", "Streams", "Playback"):
            self.person = None
            self.last_focus.pop("Person", None)
        if section == "Home":
            self.prepare_home()
        if section == "Music" and self.music_available():
            self.prepare_music_home()
        if section == "Library" and self.library is not None:
            self.library.load()
        if section == "Discover" and self.discover is not None:
            self.discover.load()
        if section == "Settings":
            if not self.settings_values:
                self.settings_hub.show_loading()
            self.load_settings_values()
        if section not in ("Home", "Discover", "Search", "Library", "Details", "Streams",
                           "Person"):
            self.set_tint(None)
        self.prune_music_pages()
        self.update_music_bar()
        self.restore_focus()

    def open_section(self, name: str) -> None:
        self.reset_exit()
        if self.active_profile is None or self.busy:
            return
        if (name in ("Settings", "Addons") and self.profile_lock.settings_locked
                and not self.settings_unlocked):
            def unlocked() -> None:
                self.settings_unlocked = True
                self.open_section(name)

            self.ask_pin(self.page_focus() or self.rail_button("Home"), "Settings are locked",
                         self.profile_lock.pin, unlocked)
            return
        if self.playback is not None:
            self.stop_playback()
        if name == self.section():
            if name == "Home":
                self.scroll_home_to_top()
            return
        if name == "Music" and not self.music_available():
            return
        if name == "Music":
            self.prepare_music_home()
        if name == "Addons":
            self.render_addons([], "Loading addons…", loading=True)
        if self.section() != "Home":
            self.nav.pop_to_tag("Home")
        if name != "Home":
            self.nav.push_by_tag(name)
            if name == "Addons":
                self.load_addons()
        self.restore_focus()

    def scroll_home_to_top(self) -> None:
        if self.home is None:
            return
        rows = self.home.focus_rows()
        if rows:
            rows[0][0].grab_focus()
        adjustment = self.home.scroll.get_vadjustment()
        adjustment.set_value(adjustment.get_lower())

    def reset_exit(self) -> None:
        self.policy.reset()
        if self.exit_toast is not None:
            self.exit_toast.dismiss()
            self.exit_toast = None

    def move_settings_focus(self, focus: Gtk.Widget | None, direction: str) -> bool:
        """Categories on the left, the current category's rows on the right."""
        hub = self.settings_hub
        categories = [button for button in hub.categories if button.get_visible()]
        category = hub.category_of(focus)
        pane = hub.pane_of(focus)
        if category is not None:
            if direction in ("up", "down"):
                categories[next_index(categories.index(focus), direction, len(categories))
                           ].grab_focus()
            elif direction == "right":
                row = hub.entry_row(category)
                if row is not None:
                    row.grab_focus()
        elif pane is not None:
            rows = hub.rows[pane]
            if direction in ("up", "down"):
                rows[next_index(rows.index(focus), direction, len(rows))].grab_focus()
            elif direction == "left":
                hub.category_buttons[pane].grab_focus()
        else:
            self.restore_focus()
        return True

    def rail_button(self, section: str) -> Gtk.Button:
        """The rail entry for a page; pages without one (Addons, hidden Discover) use Home."""
        button = self.rail.buttons.get(section)
        if button is None or not button.get_visible():
            button = self.rail.buttons["Home" if section != "Addons" else "Settings"]
        return button

    def remember_browse_row(self, row: list[Gtk.Widget], focus: Gtk.Widget) -> None:
        self.row_memory.pop(id(row), None)
        self.row_memory[id(row)] = focus
        if len(self.row_memory) > 128:
            self.row_memory.pop(next(iter(self.row_memory)))

    def move_browse_focus(self, section: str, focus: Gtk.Widget | None, direction: str) -> bool:
        """D-pad between rows of cards. Every row remembers its last focused card."""
        rail_button = self.rail_button(section) if self.rail.get_visible() else None
        rows = self.focus_rows(section)
        for row_index, row in enumerate(rows):
            try:
                index = row.index(focus)
            except ValueError:
                continue
            if direction == "left" and index == 0:
                if rail_button is not None:
                    rail_button.grab_focus()
            elif direction in ("left", "right"):
                target = row[next_index(index, direction, len(row))]
                self.remember_browse_row(row, target)
                target.grab_focus()
            else:
                self.remember_browse_row(row, focus)
                target_row = rows[next_index(row_index, direction, len(rows))]
                remembered = self.row_memory.get(id(target_row))
                if remembered in target_row:
                    remembered.grab_focus()
                else:
                    target_row[min(index, len(target_row) - 1)].grab_focus()
            return True
        self.restore_focus()
        return True

    def show_dialog(self, dialog: Gtk.Window) -> None:
        self.dialog = dialog
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        self.remote.attach_back_controller(dialog)
        dialog.connect("close-request", self.dialog_closed)
        dialog.present()

    def dialog_closed(self, *_args: object) -> bool:
        self.dialog = None
        self.restore_focus()
        if self.pending_title_link is not None:
            GLib.idle_add(self.open_pending_title)
        return False

    def text_controls(self) -> tuple[TextEntry, Gtk.Widget] | None:
        if isinstance(self.popover, TextDialog):
            return self.popover.form.entry, self.popover.form.cancel
        if self.popover is None and self.dialog is None and self.section() == "Search":
            if self.search is not None:
                return self.search.entry, self.search.search_button
        return None

    def handle_back(self) -> None:
        controls = self.text_controls()
        if controls is None:
            self.finish_back()
            return
        self.reset_exit()
        entry, dismiss_to = controls

        def finish() -> None:
            if self.text_controls() == controls:
                self.finish_back()

        entry.back(finish, dismiss_to)

    def finish_back(self) -> None:
        if self.section() == "Settings" and self.popover is None and self.dialog is None:
            pane = self.settings_hub.pane_of(self.page_focus())
            if pane is not None:
                self.reset_exit()
                self.settings_hub.category_buttons[pane].grab_focus()
                return
        if (self.playback is not None and self.popover is None and self.dialog is None
                and self.playback.hide_hud()):
            self.reset_exit()
            return
        pop = self.popover
        section = self.section()
        adjustment = self.home.scroll.get_vadjustment() if section == "Home" and self.home else None
        result = self.policy.decide(time.monotonic(), overlay=pop is not None or self.dialog is not None,
                                    playing=self.player_stop is not None,
                                    depth=self.nav.get_navigation_stack().get_n_items(),
                                    root=section in DESTINATIONS and section != "Home",
                                    scrolled_home=adjustment is not None
                                    and adjustment.get_value() > adjustment.get_lower())
        if self.busy and result in (Back.HOME, Back.POP):
            return
        if result == Back.CLOSE_OVERLAY:
            if pop is not None:
                pop.popdown()
            elif self.dialog is not None:
                self.dialog.close()
        elif result == Back.STOP_PLAYER:
            stop, self.player_stop = self.player_stop, None
            if stop is not None:
                stop()
            self.restore_focus()
        elif result == Back.HOME:
            # Addons is opened from Settings, so Back returns there.
            self.open_section("Settings" if section == "Addons" else "Home")
        elif result == Back.TOP:
            self.reset_exit()
            self.scroll_home_to_top()
        elif result == Back.POP:
            self.nav.pop()
        elif result == Back.EXIT:
            self.close()
        else:
            if self.exit_toast is not None:
                self.exit_toast.dismiss()
            self.exit_toast = Adw.Toast.new("Press Back again to exit")
            self.exit_toast.set_timeout(2)
            self.toast.add_toast(self.exit_toast)

    def handle_action(self, action: Action, digit: int | None = None) -> bool:
        self.last_input = time.monotonic()
        if self.ambient.active:
            self.ambient.stop()  # the press only wakes the screen; focus is where it was
            return True
        if action == Action.BACK:
            self.handle_back()
            return True
        self.reset_exit()
        if self.auto_pick is not None and self.section() == "Streams":
            self.auto_pick.cancel()  # any button: the viewer chooses
        if self.busy:
            return True
        root = self.dialog or self
        focus = self.page_focus() if root is self else root.get_focus()
        pop = self.popover
        controls = self.text_controls()
        editing = False
        if controls is not None:
            entry, _ = controls
            if action == Action.OK_SHORT and entry.focused():
                entry.open_keyboard()
                return True
            editing = pop is not None or entry.focused() or entry.keys.get_visible()
            if editing and action not in DIRECTIONS and action != Action.OK_SHORT:
                return True
        if self.playback is not None and pop is None and self.dialog is None:
            if action == Action.OK_LONG:
                view = self.playback
                self.remote.after_ok_release(lambda: view.handle_action(action, focus)
                                             if self.playback is view else None)
                return True
            return self.playback.handle_action(
                Action.AUDIO_TRACK if action == Action.MUSIC_NEXT else action, focus)
        if pop is None and self.dialog is None and not editing and self.music_controls(action, focus):
            return True
        if action in DIRECTIONS:
            direction = DIRECTIONS[action]
            if pop is not None or self.dialog is not None:
                (pop or root).child_focus(GTK_DIRECTIONS[direction])
                return True
            section = self.section()
            rail = self.rail.visible_buttons()
            if focus in rail:
                if direction == "right":
                    self.restore_focus()
                elif direction in ("up", "down"):
                    index = rail.index(focus)
                    if direction == "down" and index == len(rail) - 1 and self.music_bar.get_visible():
                        self.music_now_button.grab_focus()
                    else:
                        rail[next_index(index, direction, len(rail))].grab_focus()
                return True
            if section == "Settings":
                return self.move_settings_focus(focus, direction)
            if section.startswith("Music · ") or section == "Music":
                return self.move_browse_focus(section, focus, direction)
            if section in ("Home", "Details", "Search", "Library", "Discover", "Streams", "Addons",
                           "Person"):
                return self.move_browse_focus(section, focus, direction)
            cards = self.cards.get(section, [])
            if not cards:
                return True
            index = cards.index(focus) if focus in cards else 0
            if section in ("Profiles", "Choose a profile", "Loading"):
                target = grid_index(index, direction, len(cards))
            elif direction == "left" and section in ("Settings", "Addons"):
                self.rail_button(section).grab_focus()
                return True
            elif section in ("Addons", "Home rows", "Subtitles"):
                target = next_index(index, direction, len(cards)) if direction in ("up", "down") else index
            else:
                target = next_index(index, direction, len(cards)) if direction in ("left", "right") else index
            cards[target].grab_focus()
            return True
        if action == Action.OK_SHORT:
            if isinstance(focus, Gtk.Button):
                focus.emit("clicked")
            return True
        if action == Action.OK_LONG:
            if pop is None and isinstance(self.nav.get_visible_page().get_child(), MusicView):
                self.remote.after_ok_release(lambda: self.music_context(focus))
                return True
            if (self.section() in ("Home", "Search", "Library")
                    and isinstance(focus, PosterCard) and pop is None):
                self.remote.after_ok_release(lambda: self.context_menu(focus))
            return True
        return False
