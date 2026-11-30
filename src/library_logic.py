"""Watch state for Library filters, sorts and completion, and bulk watched marks (pure logic)."""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .db import Progress

FILTERS = ("All", "Movies", "Series", "Unwatched", "In progress", "Watched")
SORTS = ("Recently added", "Title", "Last watched", "Year", "Rating")
SETTING = "library_view"  # {"filter": ..., "sort": ...}
RECENT = "recent"  # Home row key: Recently Watched
RECENT_LIMIT = 20


@dataclass
class WatchState:
    watched: bool = False  # movie watched
    episodes: set[str] = field(default_factory=set)  # watched episode ids
    resumable: bool = False  # something to continue
    last: str = ""  # newest progress timestamp


def watch_states(progress: Iterable[Progress]) -> dict[tuple[str, str], WatchState]:
    states: dict[tuple[str, str], WatchState] = {}
    for item in progress:
        state = states.setdefault((item.type, item.meta_id), WatchState())
        if item.watched:
            if item.type == "series" and item.video_id:
                state.episodes.add(item.video_id)
            else:
                state.watched = True
        elif item.position_s > 0:
            state.resumable = True
        state.last = max(state.last, item.updated_at or "")
    return states


def episodes(meta: dict[str, Any], season: int | None = None) -> list[str]:
    """Episode ids of the series (specials excluded unless asked for season 0)."""
    found = []
    for video in meta.get("videos") or []:
        if not isinstance(video, dict) or not isinstance(video.get("id"), str):
            continue
        number = video.get("season")
        number = number if isinstance(number, int) and not isinstance(number, bool) else None
        if season is None and number not in (None, 0) or season is not None and number == season:
            found.append(video["id"])
    return found


def completion(meta: dict[str, Any], state: WatchState | None) -> tuple[int, int] | None:
    """(watched, total) episodes, or None when the episode list isn't known."""
    ids = episodes(meta)
    if not ids:
        return None
    watched = len(set(ids) & (state.episodes if state else set()))
    return watched, len(ids)


def status(meta: dict[str, Any], state: WatchState | None) -> str:
    """"Watched", "In progress" or "Unwatched"."""
    if state is None:
        return "Unwatched"
    if meta.get("type") == "series":
        done = completion(meta, state)
        if done is not None and done[1] and done[0] == done[1]:
            return "Watched"
        return "In progress" if state.episodes or state.resumable else "Unwatched"
    if state.watched:
        return "Watched"
    return "In progress" if state.resumable else "Unwatched"


def matches(meta: dict[str, Any], state: WatchState | None, name: str) -> bool:
    if name == "Movies":
        return meta.get("type") == "movie"
    if name == "Series":
        return meta.get("type") == "series"
    if name in ("Unwatched", "In progress", "Watched"):
        return status(meta, state) == name
    return True


def _year(meta: dict[str, Any]) -> int:
    for key in ("year", "releaseInfo", "released"):
        text = str(meta.get(key) or "")
        if len(text) >= 4 and text[:4].isdigit():
            return int(text[:4])
    return 0


def _rating(meta: dict[str, Any]) -> float:
    try:
        return float(meta.get("imdbRating") or 0)
    except (TypeError, ValueError):
        return 0.0


def sort_items(items: list[dict[str, Any]], name: str,
               states: dict[tuple[str, str], WatchState]) -> list[dict[str, Any]]:
    """Recently added keeps the stored order. Unknown years/ratings go last."""
    def title(meta: dict[str, Any]) -> str:
        return str(meta.get("name") or meta.get("id") or "").casefold()

    if name == "Title":
        return sorted(items, key=title)
    if name == "Last watched":
        return sorted(items, key=lambda meta: states.get(
            (meta.get("type"), meta.get("id")), WatchState()).last, reverse=True)
    if name == "Year":
        return sorted(items, key=lambda meta: (-_year(meta), title(meta)))
    if name == "Rating":
        return sorted(items, key=lambda meta: (-_rating(meta), title(meta)))
    return list(items)


def bulk_marks(meta: dict[str, Any], season: int | None, watched: bool,
               now: datetime | None = None) -> list[Progress]:
    """Progress rows that mark a season (or the whole series) watched or unwatched."""
    stamp = (now or datetime.now(timezone.utc)).isoformat()
    return [Progress("series", str(meta["id"]), video_id, 0, 0, watched, stamp)
            for video_id in episodes(meta, season)]


def recently_watched(progress: Iterable[Progress], limit: int = RECENT_LIMIT
                     ) -> list[tuple[str, str]]:
    """(type, meta id) of titles with something watched, newest first."""
    seen: dict[tuple[str, str], str] = {}
    for item in progress:
        if item.watched:
            key = (item.type, item.meta_id)
            seen[key] = max(seen.get(key, ""), item.updated_at or "")
    return [key for key, _ in sorted(seen.items(), key=lambda pair: pair[1],
                                     reverse=True)][:limit]


def load_view(stored: object) -> tuple[str, str]:
    data = stored if isinstance(stored, dict) else {}
    chosen = data.get("filter")
    order = data.get("sort")
    return (chosen if chosen in FILTERS else "All", order if order in SORTS else SORTS[0])
