"""Per-profile order and visibility of Home rows (pure logic, no GTK)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

CONTINUE = "continue"
WATCHLIST = "watchlist"
SETTING = "home_rows"


def catalog_key(addon_url: str, type_: str, catalog_id: str) -> str:
    return f"{addon_url}|{type_}|{catalog_id}"


@dataclass(frozen=True)
class RowLayout:
    """Stored as {"order": [keys], "hidden": [keys]} in the profile settings."""

    order: tuple[str, ...] = ()
    hidden: frozenset[str] = frozenset()

    @classmethod
    def load(cls, stored: object) -> RowLayout:
        if not isinstance(stored, dict):
            return cls()
        order = stored.get("order", [])
        hidden = stored.get("hidden", [])
        return cls(
            tuple(key for key in order if isinstance(key, str)) if isinstance(order, list) else (),
            frozenset(key for key in hidden if isinstance(key, str))
            if isinstance(hidden, list) else frozenset(),
        )

    def dump(self) -> dict[str, list[str]]:
        return {"order": list(self.order), "hidden": sorted(self.hidden)}

    def arrange(self, keys: Iterable[str]) -> list[str]:
        """Known keys in the saved order, then new keys in their default order."""
        available = list(dict.fromkeys(keys))
        present = set(available)
        saved = [key for key in self.order if key in present]
        placed = set(saved)
        return saved + [key for key in available if key not in placed]

    def visible(self, key: str) -> bool:
        return key not in self.hidden

    def toggled(self, key: str) -> RowLayout:
        return RowLayout(self.order, self.hidden ^ {key})

    def moved(self, keys: Iterable[str], key: str, offset: int) -> RowLayout:
        order = self.arrange(keys)
        if key not in order:
            return self
        index = order.index(key)
        target = index + offset
        if not 0 <= target < len(order):
            return self
        order[index], order[target] = order[target], order[index]
        return RowLayout(tuple(order), self.hidden)
