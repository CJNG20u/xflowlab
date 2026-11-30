"""Per-profile order and visibility of Home rows (pure logic, no GTK)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

CONTINUE = "continue"
WATCHLIST = "watchlist"
SETTING = "home_rows"
TRAKT_LIST_PREFIX = "trakt-list:"
COLLECTION_PREFIX = "collection:"
FAVORITES = "favorites"
# Rows added in later versions that stay off until the viewer shows them (no surprise rows).
OPT_IN = frozenset({"recent", "upnext", "trakt-trending-movies", "trakt-trending-series",
                    "trakt-recommended-movies", "trakt-recommended-series",
                    "trakt-boxoffice", "trakt-new-digital", "upcoming"})


def opt_in(key: str) -> bool:
    return (key in OPT_IN or key == FAVORITES
            or key.startswith((TRAKT_LIST_PREFIX, COLLECTION_PREFIX)))


def collection_row_key(collection_id: int, favorite: bool) -> str:
    return FAVORITES if favorite else f"{COLLECTION_PREFIX}{collection_id}"


def catalog_key(addon_url: str, type_: str, catalog_id: str) -> str:
    return f"{addon_url}|{type_}|{catalog_id}"


@dataclass(frozen=True)
class RowLayout:
    """Stored as {"order": [keys], "hidden": [keys]} in the profile settings."""

    order: tuple[str, ...] = ()
    hidden: frozenset[str] = frozenset()
    shown: frozenset[str] = frozenset()  # opt-in rows switched on

    @classmethod
    def load(cls, stored: object) -> RowLayout:
        if not isinstance(stored, dict):
            return cls()
        order = stored.get("order", [])
        hidden = stored.get("hidden", [])
        shown = stored.get("shown", [])
        return cls(
            tuple(key for key in order if isinstance(key, str)) if isinstance(order, list) else (),
            frozenset(key for key in hidden if isinstance(key, str))
            if isinstance(hidden, list) else frozenset(),
            frozenset(key for key in shown if isinstance(key, str) and opt_in(key))
            if isinstance(shown, list) else frozenset(),
        )

    def dump(self) -> dict[str, list[str]]:
        return {"order": list(self.order), "hidden": sorted(self.hidden),
                "shown": sorted(self.shown)}

    def arrange(self, keys: Iterable[str]) -> list[str]:
        """Known keys in the saved order, then new keys in their default order."""
        available = list(dict.fromkeys(keys))
        present = set(available)
        saved = list(dict.fromkeys(key for key in self.order if key in present))
        placed = set(saved)
        return saved + [key for key in available if key not in placed]

    def visible(self, key: str) -> bool:
        if opt_in(key):
            return key in self.shown
        return key not in self.hidden

    def toggled(self, key: str) -> RowLayout:
        if opt_in(key):
            return RowLayout(self.order, self.hidden, self.shown ^ {key})
        return RowLayout(self.order, self.hidden ^ {key}, self.shown)

    def moved(self, keys: Iterable[str], key: str, offset: int) -> RowLayout:
        order = self.arrange(keys)
        if key not in order:
            return self
        index = order.index(key)
        target = index + offset
        if not 0 <= target < len(order):
            return self
        order[index], order[target] = order[target], order[index]
        visible = set(order)
        reordered = iter(order)
        saved = [next(reordered) if old in visible else old for old in dict.fromkeys(self.order)]
        return RowLayout((*saved, *reordered), self.hidden, self.shown)
