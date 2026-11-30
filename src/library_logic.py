"""Watch state for Library filters, sorts and completion, and bulk watched marks (pure logic)."""
from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .db import LibraryItem, Progress

FILTERS = ("All", "Movies", "Series", "Unwatched", "In progress", "Watched")
SORTS = ("Recently added", "Title", "Last watched", "Year", "Rating")
SETTING = "library_view"  # {"filter": ..., "sort": ...}
RECENT = "recent"  # Home row key: Recently Watched
RECENT_LIMIT = 20
UP_NEXT = "upnext"  # Home row key: Up Next (next unwatched episode of series you watch)
UP_NEXT_LIMIT = 12
UPCOMING = "upcoming"  # Home row key: Upcoming Episodes (next two weeks)
UPCOMING_DAYS = 14


def collection_view_key(collection_id: int) -> str:
    return f"{SETTING}:{collection_id}"


def library_meta(item: LibraryItem) -> dict[str, Any]:
    try:
        data = json.loads(item.meta_json)
    except ValueError:
        data = {}
    return {**(data if isinstance(data, dict) else {}), "id": item.meta_id, "type": item.type}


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


def up_next_candidates(progress: Iterable[Progress], limit: int = UP_NEXT_LIMIT
                       ) -> list[tuple[str, str]]:
    """(series id, last watched episode id), newest first, for series whose most recent
    activity is a finished episode and that have nothing half-watched (that's Continue)."""
    latest: dict[str, Progress] = {}
    busy: set[str] = set()
    for item in progress:
        if item.type != "series":
            continue
        if not item.watched and item.position_s > 0:
            busy.add(item.meta_id)
        current = latest.get(item.meta_id)
        if current is None or (item.updated_at or "") > (current.updated_at or ""):
            latest[item.meta_id] = item
    ready = [item for meta_id, item in latest.items()
             if item.watched and meta_id not in busy and item.video_id != meta_id]
    ready.sort(key=lambda item: item.updated_at or "", reverse=True)
    return [(item.meta_id, item.video_id) for item in ready[:limit]]


def next_episode(meta: dict[str, Any], last_video_id: str, watched: set[str],
                 today: str | None = None) -> dict[str, Any] | None:
    """The first released, unwatched regular episode after ``last_video_id``."""
    today = today or datetime.now(timezone.utc).date().isoformat()

    def number(video: dict[str, Any], key: str) -> int:
        value = video.get(key)
        return value if isinstance(value, int) else -1

    videos = sorted((video for video in meta.get("videos") or []
                     if isinstance(video, dict) and isinstance(video.get("id"), str)
                     and number(video, "season") > 0 and number(video, "episode") >= 0),
                    key=lambda video: (number(video, "season"), number(video, "episode")))
    ids = [video["id"] for video in videos]
    if last_video_id not in ids:
        return None
    for video in videos[ids.index(last_video_id) + 1:]:
        released = video.get("released")
        if isinstance(released, str) and released[:10] > today:
            return None  # the next one hasn't aired yet
        if video["id"] not in watched:
            return video
    return None


def followed_series(progress: Iterable[Progress], limit: int = 20) -> list[str]:
    """Series ids you have watched something of, most recent first."""
    latest: dict[str, str] = {}
    for item in progress:
        if item.type == "series" and (item.watched or item.position_s > 0):
            latest[item.meta_id] = max(latest.get(item.meta_id, ""), item.updated_at or "")
    return [meta_id for meta_id, _ in sorted(latest.items(), key=lambda pair: pair[1],
                                             reverse=True)][:limit]


def upcoming_episodes(meta: dict[str, Any], today: str, days: int = UPCOMING_DAYS
                      ) -> list[tuple[str, dict[str, Any]]]:
    """(air date, episode) for regular episodes airing from today through ``days`` ahead."""
    try:
        last = datetime.fromisoformat(today).date().toordinal() + days
    except ValueError:
        return []
    end = datetime.fromordinal(last).date().isoformat()
    found = []
    for video in meta.get("videos") or []:
        if not isinstance(video, dict) or not isinstance(video.get("id"), str):
            continue
        released = video.get("released")
        season = video.get("season")
        if isinstance(released, str) and isinstance(season, int) and season > 0 \
                and today <= released[:10] <= end:
            found.append((released[:10], video))
    return sorted(found, key=lambda pair: (pair[0], pair[1].get("episode") or 0))


def air_label(date: str, today: str) -> str:
    """"Today", "Tomorrow" or "Wed 3 Dec"."""
    try:
        day, now = datetime.fromisoformat(date).date(), datetime.fromisoformat(today).date()
    except ValueError:
        return ""
    gap = (day - now).days
    if gap == 0:
        return "Today"
    if gap == 1:
        return "Tomorrow"
    return f"{day:%a} {day.day} {day:%b}"
