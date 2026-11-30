"""Local filtering for fetched catalog results and per-profile search history."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from math import isfinite

from .addons import Json

HISTORY = "search_history"
SEARCH_FILTERS = "search_filters"
HISTORY_LIMIT = 12
GENRES = ("Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama",
          "Family", "Fantasy", "History", "Horror", "Mystery", "Romance", "Science Fiction",
          "Thriller", "War", "Western")
TYPES = {"": "All", "movie": "Movies", "series": "Series"}


def year(value: object) -> int:
    number = re.match(r"^\s*([0-9]{4})(?![0-9])", str(value or ""))
    return int(number[1]) if number else 0


def rating(value: object) -> float:
    if isinstance(value, bool):
        return 0
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return number if isfinite(number) and 0 <= number <= 10 else 0


@dataclass(frozen=True)
class BrowseFilters:
    year_from: int = 0
    year_to: int = 0
    minimum_rating: float = 0
    genre: str = ""
    type_: str = ""

    @classmethod
    def load(cls, data: object) -> BrowseFilters:
        if not isinstance(data, dict):
            return cls()
        start, end = year(data.get("year_from")), year(data.get("year_to"))
        if start and end and start > end:
            start = end = 0
        genre, type_ = data.get("genre"), data.get("type_")
        return cls(start, end, rating(data.get("minimum_rating")),
                   genre if genre in GENRES else "",
                   type_ if isinstance(type_, str) and type_ in TYPES else "")

    def dump(self) -> dict[str, object]:
        return asdict(self)

    def matches(self, meta: Json, type_: str) -> bool:
        if self.type_ and self.type_ != type_:
            return False
        if self.year_from or self.year_to:
            released = year(meta.get("year")) or year(meta.get("releaseInfo")) or year(
                meta.get("released"))
            if (not released or (self.year_from and released < self.year_from)
                    or (self.year_to and released > self.year_to)):
                return False
        if self.minimum_rating and rating(meta.get("imdbRating")) < self.minimum_rating:
            return False
        if self.genre:
            genres = meta.get("genres") or meta.get("genre") or []
            if isinstance(genres, str):
                genres = genres.split(",")
            if not isinstance(genres, list) or not any(
                    name.strip().casefold() == self.genre.casefold()
                    for name in genres if isinstance(name, str)):
                return False
        return True


def history(stored: object) -> list[str]:
    if not isinstance(stored, list):
        return []
    result: dict[str, str] = {}
    for item in stored:
        if isinstance(item, str) and (query := item.strip()[:120]):
            result.setdefault(query.casefold(), query)
    return list(result.values())[:HISTORY_LIMIT]


def remember_query(stored: object, query: str) -> list[str]:
    return history([query, *history(stored)])


def suggestions(queries: list[str], prefix: str) -> list[str]:
    prefix = prefix.strip().casefold()
    return [query for query in queries
            if query.casefold().startswith(prefix) and query.casefold() != prefix][:6]
