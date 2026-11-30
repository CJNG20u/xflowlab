"""Remote dialogs for Discover and Search filters."""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace
from collections.abc import Callable

from gi.repository import Gtk

from ..browse_filters import GENRES, TYPES, rating
from ..views.discover import DiscoverView
from ..views.profiles import name_editor
from ..views.search import SearchView
from ..views.tv import dialog_button, menu_list, scroll_menu


class BrowseController:
    def confirm_search_history_clear(self, anchor: Gtk.Button, clear: Callable[[], None]) -> None:
        def confirmed() -> None:
            self.close_popover()
            clear()

        self.confirm(anchor, "Clear search history?", "Clear", confirmed)

    def edit_browse_filters(self, anchor: Gtk.Button, view: SearchView | DiscoverView) -> None:
        filters = view.filters

        def number(field: str, heading: str, value: int | float, *, is_rating: bool = False) -> None:
            def save(text: str) -> None:
                text = text.strip()
                if is_rating:
                    if text and not re.fullmatch(r"(?:[0-9](?:\.[0-9])?|10(?:\.0)?)", text):
                        self.notify("Enter an IMDb rating from 0 to 10.")
                        return
                    parsed = rating(text)
                else:
                    if text and not re.fullmatch(r"[1-9][0-9]{3}", text):
                        self.notify("Enter a four-digit year.")
                        return
                    parsed = int(text) if text else 0
                updated = replace(filters, **{field: parsed})
                if updated.year_from and updated.year_to and updated.year_from > updated.year_to:
                    self.notify("The earliest year must be at or before the latest year.")
                    return
                self.close_popover()
                view.set_filters(updated)

            body, focus = name_editor(f"{value:g}" if value else "", save, numeric=True,
                                      symbols="." if is_rating else "",
                                      placeholder="Any", max_length=4)
            self.show_popover(anchor, body, focus, title=heading,
                              message="Leave blank to allow any value.")

        def choices(heading: str, options: list[tuple[str, str]], apply: Callable[[str], None]) -> None:
            def pick(value: str) -> None:
                self.close_popover()
                apply(value)

            buttons = [dialog_button(name, lambda item=value: pick(item), menu=True)
                       for value, name in options]
            self.show_popover(anchor, scroll_menu(buttons), buttons[0], title=heading)

        def clear() -> None:
            self.close_popover()
            view.clear_filters()

        buttons = [
            dialog_button(f"Earliest year · {filters.year_from or 'Any'}",
                          lambda: number("year_from", "Earliest year", filters.year_from), menu=True),
            dialog_button(f"Latest year · {filters.year_to or 'Any'}",
                          lambda: number("year_to", "Latest year", filters.year_to), menu=True),
            dialog_button(f"Minimum IMDb · {filters.minimum_rating or 'Any'}",
                          lambda: number("minimum_rating", "Minimum IMDb rating",
                                         filters.minimum_rating, is_rating=True), menu=True),
            dialog_button(f"Local genre · {filters.genre or 'Any'}", lambda: choices(
                "Local genre", [("", "Any genre"), *((item, item) for item in GENRES)],
                lambda item: view.set_filters(replace(filters, genre=item))), menu=True),
        ]
        if isinstance(view, SearchView):
            buttons.append(dialog_button(f"Type · {TYPES[filters.type_]}", lambda: choices(
                "Content type", list(TYPES.items()),
                lambda item: view.set_filters(replace(filters, type_=item))), menu=True))
        elif (sorts := view.provider_sorts()):
            buttons.append(dialog_button(f"Addon sort · {view.provider_sort or 'Default'}",
                                         lambda: choices("Addon sort",
                                             [("", "Default"), *((item, item) for item in sorts)],
                                             view.set_sort), menu=True))
        buttons.append(dialog_button("Clear all filters", clear, menu=True))
        self.show_popover(anchor, menu_list(buttons), buttons[0], title="Filters",
                          message="Year, IMDb rating and local genre apply to fetched results.")
