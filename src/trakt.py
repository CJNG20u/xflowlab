"""Profile-scoped Trakt authentication, playback events and sync."""
from __future__ import annotations

import re
from collections import OrderedDict
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from math import isfinite
from threading import Lock
from time import monotonic, sleep, time
from typing import Any
from urllib.parse import quote

import requests

from .app_info import VERSION
from .db import ProfileData, Progress, TraktAuth
from .home_rows import TRAKT_LIST_PREFIX
from . import sync_queue

API = "https://api.trakt.tv"
SYNC_INTERVAL = 15 * 60
CREDENTIALS = "trakt_credentials"
CACHE = "trakt_snapshot"
DISCOVER_CACHE = "trakt_discover"  # {row key: {"at": unix time, "items": [metas]}}
DISCOVER_TTL = 6 * 3600
# Home row key -> (Trakt path, Stremio type, needs sign-in)
DISCOVER_ROWS = {
    "trakt-trending-movies": ("/movies/trending", "movie", False),
    "trakt-trending-series": ("/shows/trending", "series", False),
    "trakt-recommended-movies": ("/recommendations/movies", "movie", True),
    "trakt-recommended-series": ("/recommendations/shows", "series", True),
    "trakt-boxoffice": ("/movies/boxoffice", "movie", False),
    # Path filled in with the last 30 days; most-voted first so known titles lead.
    "trakt-new-digital": ("/calendars/all/dvd/{start}/31", "movie", False),
}
DISCOVER_NAMES = {
    "trakt-trending-movies": "Trending Movies · Trakt",
    "trakt-trending-series": "Trending Series · Trakt",
    "trakt-recommended-movies": "Recommended Movies · Trakt",
    "trakt-recommended-series": "Recommended Series · Trakt",
    "trakt-boxoffice": "Box Office · Trakt",
    "trakt-new-digital": "New on Disc & Digital · Trakt",
}
LIST_TTL = 15 * 60
IMDB = re.compile(r"tt[0-9]+")


class TraktError(Exception):
    pass


@dataclass(frozen=True)
class TraktCredentials:
    client_id: str = field(default="", repr=False)
    secret: str = field(default="", repr=False)

    @classmethod
    def load(cls, raw: object) -> TraktCredentials:
        if not isinstance(raw, dict):
            return cls()
        client_id, secret = raw.get("client_id"), raw.get("secret")
        if not isinstance(client_id, str) or not isinstance(secret, str):
            return cls()
        if not all(re.fullmatch(r"[A-Za-z0-9_-]{16,128}", value)
                   for value in (client_id, secret)):
            return cls()
        return cls(client_id, secret)

    def save(self, profile: ProfileData) -> None:
        if self == self.load(profile.get_setting(CREDENTIALS)):
            return
        profile.clear_trakt((CACHE, DISCOVER_CACHE, sync_queue.QUEUE_SETTING,
                             sync_queue.STATUS_SETTING, CREDENTIALS),
                            (CREDENTIALS, asdict(self)) if self.client_id else None)


@dataclass(frozen=True)
class DeviceCode:
    code: str
    user_code: str
    url: str
    interval: int
    deadline: float

    @property
    def qr_url(self) -> str:
        return self.url.rstrip("/") + "/" + quote(self.user_code, safe="")


@dataclass(frozen=True)
class Pending:
    interval: int


def timestamp(value: str | None) -> float:
    if value is None:
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.replace(tzinfo=parsed.tzinfo or timezone.utc).timestamp()
    except (AttributeError, ValueError, OverflowError):
        return float("-inf")


def imdb(media: dict[str, Any]) -> str:
    ids = media.get("ids")
    item_id = ids.get("imdb") if isinstance(ids, dict) else None
    return item_id if isinstance(item_id, str) and IMDB.fullmatch(item_id) else ""


def progress_key(item: Progress) -> tuple[str, str, str]:
    return item.type, item.meta_id, item.video_id if item.type == "series" else ""


def merge_progress(local: list[Progress], remote: list[Progress]) -> list[Progress]:
    merged: dict[tuple[str, str, str], Progress] = {}
    for item in (*local, *remote):
        key = progress_key(item)
        if key not in merged or timestamp(item.updated_at) > timestamp(merged[key].updated_at):
            merged[key] = item
    return sorted(merged.values(), key=lambda item: timestamp(item.updated_at), reverse=True)


def cached_snapshot(profile: ProfileData) -> tuple[list[Progress], list[dict[str, Any]]]:
    """Remote progress plus deduplicated plan-to-watch titles from signed-in providers."""
    from .simkl import cached_progress as simkl_progress, cached_watchlist

    simkl, simkl_watchlist = simkl_progress(profile), cached_watchlist(profile)
    snapshot = profile.get_setting(CACHE, {})
    if not isinstance(snapshot, dict) or not profile.get_trakt_auth():
        return merge_progress([], simkl), simkl_watchlist
    trakt = [Progress(**item) for item in snapshot.get("progress", [])]
    watches = {}
    for item in [*snapshot.get("watchlist", []), *simkl_watchlist]:
        watches.setdefault((item.get("type"), item.get("id")), item)
    return merge_progress(trakt, simkl), list(watches.values())


def list_progress(profile: ProfileData) -> list[Progress]:
    return merge_progress(profile.list_progress(), cached_snapshot(profile)[0])


class TraktClient:
    """Use one instance from a serialized worker to keep token rotation ordered."""

    def __init__(self, client_id: str = "", secret: str = "",
                 session: requests.Session | None = None) -> None:
        self.client_id = client_id
        self.secret = secret
        self.session = session if session is not None else requests.Session()
        self.list_cache: OrderedDict[tuple[ProfileData, str, str, int],
                                     tuple[float, tuple[list[dict[str, Any]], bool]]] = OrderedDict()
        self.list_lock = Lock()
        self.memo: dict[str, tuple[float, Any]] = {}  # public answers, six hours

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.secret)

    def close(self) -> None:
        self.session.close()

    def request(self, method: str, path: str, token: str = "", **kwargs: Any) -> requests.Response:
        if not self.configured:
            raise TraktError("Trakt is not configured. Enter your application credentials in Settings.")
        headers = {"trakt-api-version": "2", "trakt-api-key": self.client_id,
                   "Content-Type": "application/json", "User-Agent": f"xCinemaLab/{VERSION}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        try:
            return self.session.request(method, API + path, headers=headers, timeout=10,
                                        allow_redirects=False, **kwargs)
        except requests.RequestException:
            raise TraktError("Could not reach Trakt.") from None

    @staticmethod
    def data(response: requests.Response) -> Any:
        if not 200 <= response.status_code < 300:
            raise TraktError(f"Trakt returned HTTP {response.status_code}.")
        if response.status_code == 204:
            return []
        try:
            return response.json()
        except ValueError:
            raise TraktError("Trakt returned invalid data.") from None

    def test_connection(self) -> None:
        self.data(self.request("GET", "/movies/trending?limit=1"))

    def device_code(self) -> DeviceCode:
        data = self.data(self.request("POST", "/oauth/device/code",
                                     json={"client_id": self.client_id}))
        return DeviceCode(data["device_code"], data["user_code"], data["verification_url"],
                          max(1, data["interval"]), monotonic() + data["expires_in"])

    def poll(self, device: DeviceCode) -> TraktAuth | Pending:
        if monotonic() >= device.deadline:
            raise TraktError("The Trakt code expired.")
        response = self.request("POST", "/oauth/device/token", json={
            "code": device.code, "client_id": self.client_id, "client_secret": self.secret,
        })
        if response.status_code == 400:
            return Pending(device.interval)
        if response.status_code == 429:
            try:
                delay = int(response.headers.get("Retry-After", 0))
            except ValueError:
                delay = 0
            return Pending(max(device.interval + 5, delay))
        errors = {404: "The Trakt code is invalid.", 409: "The Trakt code was already used.",
                  410: "The Trakt code expired.", 418: "Trakt sign-in was denied."}
        if response.status_code in errors:
            raise TraktError(errors[response.status_code])
        data = self.data(response)
        user = self.data(self.request("GET", "/users/settings", data["access_token"]))["user"]
        return self.auth(data, user.get("username") or user["ids"]["slug"])

    @staticmethod
    def auth(data: dict[str, Any], username: str) -> TraktAuth:
        return TraktAuth(data["access_token"], data["refresh_token"],
                         int(data.get("created_at", time()) + data["expires_in"]), username)

    def refresh(self, profile: ProfileData, auth: TraktAuth) -> TraktAuth:
        response = self.request("POST", "/oauth/token", json={
            "refresh_token": auth.refresh_token, "client_id": self.client_id,
            "client_secret": self.secret, "grant_type": "refresh_token",
            "redirect_uri": "urn:ietf:wg:oauth:2.0:oob",
        })
        if response.status_code in (400, 401):
            raise TraktError("Trakt sign-in expired. Sign out and sign in again.")
        updated = self.auth(self.data(response), auth.username)
        if not profile.replace_trakt_auth(auth, updated):
            raise TraktError("The Trakt session changed. Try again.")
        return updated

    def authenticated(self, profile: ProfileData, method: str, path: str,
                      **kwargs: Any) -> requests.Response:
        auth = profile.get_trakt_auth()
        if auth is None:
            raise TraktError("Sign in to Trakt first.")
        refreshed = auth.expires_at <= time() + 60
        if refreshed:
            auth = self.refresh(profile, auth)
        response = self.request(method, path, auth.access_token, **kwargs)
        if response.status_code == 401 and not refreshed:
            auth = self.refresh(profile, auth)
            response = self.request(method, path, auth.access_token, **kwargs)
        if response.status_code == 429:
            try:
                delay = float(response.headers.get("Retry-After", "1"))
            except ValueError:
                delay = 1
            if 0 <= delay <= 10:
                sleep(delay)
                response = self.request(method, path, auth.access_token, **kwargs)
        return response

    def pages(self, profile: ProfileData, path: str, **params: str) -> list[dict[str, Any]]:
        rows = []
        page = 1
        while True:
            response = self.authenticated(profile, "GET", path, params={**params, "page": page,
                                                                       "limit": 100})
            data = self.data(response)
            if not isinstance(data, list):
                raise TraktError("Trakt returned invalid sync data.")
            rows.extend(data)
            if page >= int(response.headers.get("X-Pagination-Page-Count", 1)):
                return rows
            page += 1

    def custom_lists(self, profile: ProfileData) -> list[tuple[str, str]]:
        """Return the signed-in viewer's lists. Call from a worker."""
        if profile.get_trakt_auth() is None:
            return []
        output: dict[str, str] = {}
        page = 1
        while True:
            rows, more = self.custom_list_page(profile, "", page, 100)
            for row in rows:
                ids = row.get("ids")
                list_id = ids.get("trakt") if isinstance(ids, dict) else None
                name = row.get("name")
                if type(list_id) is int and list_id > 0 and isinstance(name, str) and name.strip():
                    output.setdefault(f"{TRAKT_LIST_PREFIX}{list_id}", f"{name.strip()} · Trakt")
            if not more or not rows:
                return list(output.items())
            page += 1

    def custom_list_items(self, profile: ProfileData, key: str, page: int
                          ) -> tuple[list[dict[str, Any]], bool]:
        """One page in Trakt list order, with playable movie and series identities."""
        list_id = key.removeprefix(TRAKT_LIST_PREFIX)
        if key == list_id or re.fullmatch(r"[1-9][0-9]*", list_id) is None:
            raise TraktError("Invalid Trakt list.")
        rows, more = self.custom_list_page(profile, f"/{list_id}/items", page, 24)
        items = {}
        for row in rows:
            type_ = {"movie": "movie", "show": "series"}.get(str(row.get("type")))
            if type_:
                for meta in discover_metas([row], type_):
                    items.setdefault((type_, meta["id"]), meta)
        return list(items.values()), more

    def custom_list_page(self, profile: ProfileData, suffix: str, page: int, limit: int
                         ) -> tuple[list[dict[str, Any]], bool]:
        auth = profile.get_trakt_auth()
        if auth is None:
            raise TraktError("Sign in to Trakt first.")
        key = (profile, auth.username, suffix, page)
        with self.list_lock:
            cached = self.list_cache.get(key)
            if cached and monotonic() - cached[0] < LIST_TTL:
                self.list_cache.move_to_end(key)
                return cached[1]
        response = self.authenticated(profile, "GET", f"/users/me/lists{suffix}",
                                      params={"page": page, "limit": limit})
        rows = self.data(response)
        if not isinstance(rows, list):
            raise TraktError("Trakt returned invalid list data.")
        try:
            more = page < int(response.headers.get("X-Pagination-Page-Count", page))
        except (TypeError, ValueError):
            raise TraktError("Trakt returned invalid pagination data.") from None
        result = ([row for row in rows if isinstance(row, dict)], more)
        with self.list_lock:
            current = profile.get_trakt_auth()
            if current is None or current.username != auth.username:
                raise TraktError("The Trakt account changed. Try again.")
            self.list_cache[key] = (monotonic(), result)
            self.list_cache.move_to_end(key)
            if len(self.list_cache) > 64:
                self.list_cache.popitem(last=False)
        return result

    def clear_custom_lists(self, profile: ProfileData) -> None:
        with self.list_lock:
            for key in tuple(self.list_cache):
                if key[0] == profile:
                    del self.list_cache[key]

    def discover(self, profile: ProfileData, key: str, *, now: float | None = None
                 ) -> list[dict[str, Any]]:
        """Metas for a Trakt Home row (trending is public, recommendations need sign-in).

        Cached per profile for six hours; blocking, call on a worker."""
        path, type_, private = DISCOVER_ROWS[key]
        now = time() if now is None else now
        auth = profile.get_trakt_auth() if private else None
        if private and auth is None:
            return []
        stored = profile.get_setting(DISCOVER_CACHE)
        cache = stored if isinstance(stored, dict) else {}
        entry = cache.get(key)
        owner = auth.username if auth is not None else ""
        if isinstance(entry, dict) and isinstance(entry.get("items"), list) \
                and entry.get("owner", "") == owner \
                and 0 <= now - float(entry.get("at") or 0) < DISCOVER_TTL:
            return entry["items"]
        params: dict[str, str] = {"limit": "30"}
        if "{start}" in path:
            start = datetime.fromtimestamp(now, timezone.utc).date().toordinal() - 30
            path = path.format(start=datetime.fromordinal(start).date().isoformat())
            params = {"extended": "full"}
        if private:
            response = self.authenticated(profile, "GET", path, params=params)
        else:
            response = self.request("GET", path, params=params)
        data = self.data(response)
        rows = data if isinstance(data, list) else []
        if "extended" in params:
            rows = sorted((row for row in rows if isinstance(row, dict)),
                          key=lambda row: -votes(row.get("movie")))[:30]
        items = discover_metas(rows, type_)
        if private:
            current = profile.get_trakt_auth()
            if current is None or current.username != owner:
                return []
        profile.set_setting(DISCOVER_CACHE, {**cache, key: {
            "at": now, "items": items, "owner": owner,
        }})
        return items

    def public(self, path: str, **params: str) -> Any:
        """Public Trakt data (client id only), cached in memory for six hours."""
        key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))
        cached = self.memo.get(key)
        if cached is not None and monotonic() - cached[0] < DISCOVER_TTL:
            return cached[1]
        data = self.data(self.request("GET", path, params=params or None))
        self.memo[key] = (monotonic(), data)
        if len(self.memo) > 200:
            self.memo.pop(next(iter(self.memo)))
        return data

    def people(self, type_: str, item_id: str) -> list[dict[str, str]]:
        """Cast of a movie/series: name, Trakt person id (slug) and character."""
        if not IMDB.fullmatch(item_id):
            return []
        kind = "movies" if type_ == "movie" else "shows"
        data = self.public(f"/{kind}/{item_id}/people")
        cast = data.get("cast") if isinstance(data, dict) else None
        people = []
        for row in cast or []:
            person = row.get("person") if isinstance(row, dict) else None
            ids = person.get("ids") if isinstance(person, dict) else None
            person_id = (ids or {}).get("slug") or (ids or {}).get("trakt")
            if person_id and person.get("name"):
                characters = row.get("characters") or []
                people.append({"id": str(person_id), "name": str(person["name"]),
                               "character": str(characters[0]) if characters else ""})
        return people[:20]

    def related(self, type_: str, item_id: str) -> list[dict[str, Any]]:
        if not IMDB.fullmatch(item_id):
            return []
        kind = "movies" if type_ == "movie" else "shows"
        data = self.public(f"/{kind}/{item_id}/related", limit="20")
        return discover_metas(data if isinstance(data, list) else [], type_)

    def credits(self, person_id: str) -> list[dict[str, Any]]:
        """A person's films and series (as cast), newest first."""
        if not re.fullmatch(r"[\w-]+", person_id):
            return []
        metas: list[dict[str, Any]] = []
        for kind, type_ in (("movies", "movie"), ("shows", "series")):
            data = self.public(f"/people/{person_id}/{kind}")
            cast = data.get("cast") if isinstance(data, dict) else None
            metas += discover_metas(cast if isinstance(cast, list) else [], type_)
        return sorted(metas, key=lambda meta: meta.get("releaseInfo") or "", reverse=True)

    def sync(self, profile: ProfileData) -> bool:
        if not self.configured or profile.get_trakt_auth() is None:
            return False
        playback = self.pages(profile, "/sync/playback", extended="full")
        movies = self.pages(profile, "/sync/watched/movies")
        shows = self.pages(profile, "/sync/watched/shows")
        watchlist = self.pages(profile, "/sync/watchlist")
        durations = {progress_key(item): item.duration_s for item in profile.list_progress()}
        progress = merge_progress(watched_progress(movies, shows), playback_progress(playback, durations))
        snapshot = {"progress": [asdict(item) for item in progress], "watchlist": watchlist_metas(watchlist)}
        changed = snapshot != profile.get_setting(CACHE)
        if changed:
            profile.set_setting(CACHE, snapshot)
        sent, _ = self.flush(profile)
        return changed or bool(sent)

    def scrobble(self, profile: ProfileData, event: str, item: Progress) -> None:
        identity = media_identity(item)
        if not identity or not self.configured or profile.get_trakt_auth() is None:
            return
        percent = min(100, max(0, 100 * item.position_s / item.duration_s)) if item.duration_s else 0
        if event != "start" and percent < 1:
            return
        if event == "stop" and not item.watched and percent >= 80:
            event = "pause"
        kind, media = identity
        if kind == "shows":
            season = media["seasons"][0]
            episode = season["episodes"][0]["number"]
            path = f"/shows/{item.meta_id}/seasons/{season['number']}/episodes/{episode}"
            episode_data = self.data(self.authenticated(profile, "GET", path))
            payload = {"episode": {"ids": {"trakt": episode_data["ids"]["trakt"]}}}
        else:
            payload = {"movie": media}
        response = self.authenticated(profile, "POST", f"/scrobble/{event}",
                                      json={**payload, "progress": percent})
        if response.status_code == 409:
            return
        result = self.data(response)
        if event == "stop" and isinstance(result, dict) and result.get("action") == "scrobble":
            snapshot = profile.get_setting(CACHE)
            watched = replace(item, watched=True)
            profile.set_setting(CACHE, sync_queue.record_delivery(snapshot, watched))

    @staticmethod
    def on_watchlist(profile: ProfileData, type_: str, imdb: str) -> bool:
        snapshot = profile.get_setting(CACHE)
        rows = snapshot.get("watchlist") if isinstance(snapshot, dict) else None
        return any(isinstance(row, dict) and (row.get("type"), row.get("id")) == (type_, imdb)
                   for row in (rows if isinstance(rows, list) else []))

    def change_watchlist(self, profile: ProfileData, meta: dict[str, Any], *, add: bool) -> None:
        type_, imdb = meta.get("type"), meta.get("id")
        if type_ not in ("movie", "series") or not isinstance(imdb, str) or not IMDB.fullmatch(imdb):
            raise TraktError("Trakt needs an IMDb ID for this title.")
        kind = "movies" if type_ == "movie" else "shows"
        path = "/sync/watchlist" if add else "/sync/watchlist/remove"
        result = self.data(self.authenticated(profile, "POST", path,
                                              json={kind: [{"ids": {"imdb": imdb}}]}))
        missing = result.get("not_found") if isinstance(result, dict) else None
        if isinstance(missing, dict) and any(missing.values()):
            raise TraktError("Trakt could not find this title.")
        value = profile.get_setting(CACHE)
        snapshot = dict(value) if isinstance(value, dict) else {}
        rows = snapshot.get("watchlist")
        watchlist = [row for row in (rows if isinstance(rows, list) else [])
                     if isinstance(row, dict) and (row.get("type"), row.get("id")) != (type_, imdb)]
        if add:
            watchlist.insert(0, {field: meta[field] for field in ("id", "type", "name",
                                                                 "certification", "poster",
                                                                 "releaseInfo")
                                if field in meta})
        profile.set_setting(CACHE, {**snapshot, "watchlist": watchlist})

    def push_watched(self, profile: ProfileData, item: Progress, *,
                     remove: bool = False) -> None:
        """Add a watched mark to Trakt history, or remove it (``remove``)."""
        identity = media_identity(item)
        if not identity or not self.configured or profile.get_trakt_auth() is None:
            return
        kind, media = identity
        if not remove:
            target = media if kind == "movies" else media["seasons"][0]["episodes"][0]
            target["watched_at"] = item.updated_at
        path = "/sync/history/remove" if remove else "/sync/history"
        result = self.data(self.authenticated(profile, "POST", path, json={kind: [media]}))
        if any(result.get("not_found", {}).values()):
            raise TraktError("Trakt could not find this title.")

    def queue_history(self, profile: ProfileData, item: Progress, *, remove: bool = False
                      ) -> tuple[int, int]:
        if not media_identity(item) or not self.configured or profile.get_trakt_auth() is None:
            return 0, 0
        queue = profile.get_setting(sync_queue.QUEUE_SETTING)
        snapshot = profile.get_setting(CACHE)
        cached = snapshot.get("progress") if isinstance(snapshot, dict) else []
        identity = progress_key(item)
        pending = any(progress_key(sync_queue.progress(entry)) == identity
                      for entry in sync_queue.load(queue))
        known = next((row for row in cached or [] if isinstance(row, dict) and (
            row.get("type"), row.get("meta_id"), row.get("video_id")) == identity), None)
        if not remove and not pending and known is not None and known.get("watched") is True:
            return 0, len(sync_queue.load(queue))
        profile.set_setting(sync_queue.QUEUE_SETTING,
                            sync_queue.add(queue, "unwatched" if remove else "watched", item))
        return self.flush(profile)

    def flush(self, profile: ProfileData) -> tuple[int, int]:
        """Send queued history changes. Returns (sent, still waiting)."""
        def send(item: Progress, remove: bool) -> None:
            stored = profile.get_setting(CACHE)
            snapshot = dict(stored) if isinstance(stored, dict) else {}
            key = progress_key(item)
            for row in snapshot.get("progress", []):
                if not isinstance(row, dict) or (
                        row.get("type"), row.get("meta_id"), row.get("video_id")) != key:
                    continue
                if (not remove and row.get("watched") is True) or (
                        timestamp(row.get("updated_at")) > timestamp(item.updated_at)):
                    return
            self.push_watched(profile, item, remove=remove)
            rows = [row for row in snapshot.get("progress", []) if isinstance(row, dict) and
                    (row.get("type"), row.get("meta_id"), row.get("video_id")) != key]
            rows.append({**asdict(item), "watched": not remove})
            profile.set_setting(CACHE, {**snapshot, "progress": rows,
                                        "watchlist": snapshot.get("watchlist", [])})

        return sync_queue.drain(profile, sync_queue.QUEUE_SETTING, send, TraktError)


def media_identity(item: Progress) -> tuple[str, dict[str, Any]] | None:
    if not IMDB.fullmatch(item.meta_id):
        return None
    media: dict[str, Any] = {"ids": {"imdb": item.meta_id}}
    if item.type == "movie":
        return "movies", media
    match = re.fullmatch(re.escape(item.meta_id) + r":([0-9]+):([0-9]+)", item.video_id)
    if item.type == "series" and match:
        season, episode = map(int, match.groups())
        return "shows", {**media, "seasons": [{"number": season, "episodes": [{"number": episode}]}]}
    return None


def playback_progress(rows: list[dict[str, Any]],
                      durations: dict[tuple[str, str, str], float]) -> list[Progress]:
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        episode = row.get("episode")
        episode = episode if isinstance(episode, dict) and episode else None
        media = episode or row.get("movie")
        identity = row.get("show") if episode else media
        updated = row.get("paused_at")
        if not isinstance(identity, dict) or not isinstance(media, dict) or not isinstance(updated, str):
            continue
        item_id = imdb(identity)
        if not item_id or not isfinite(timestamp(updated)):
            continue
        type_ = "series" if episode else "movie"
        if episode:
            season, number = episode.get("season"), episode.get("number")
            if type(season) is not int or type(number) is not int:
                continue
            video_id = f"{item_id}:{season}:{number}"
        else:
            video_id = ""
        try:
            percent = float(row.get("progress") or 0)
            duration = float(media.get("runtime") or 0) * 60 or durations.get(
                (type_, item_id, video_id), 0)
        except (ValueError, TypeError):
            continue
        if isfinite(duration) and duration > 0 and 0 < percent <= 100:
            result.append(Progress(type_, item_id, video_id, duration * percent / 100,
                                   duration, False, updated))
    return result


def watched_progress(movies: list[dict[str, Any]], shows: list[dict[str, Any]]) -> list[Progress]:
    result = []
    for row in movies:
        item_id = imdb(row.get("movie") or {})
        updated = row.get("last_watched_at")
        if item_id and isfinite(timestamp(updated)):
            result.append(Progress("movie", item_id, "", 0, 0, True, updated))
    for row in shows:
        item_id = imdb(row.get("show") or {})
        if not item_id:
            continue
        reset = timestamp(row.get("reset_at"))
        for season in row.get("seasons", []):
            for episode in season.get("episodes", []):
                updated = episode.get("last_watched_at")
                watched_at = timestamp(updated)
                if isfinite(watched_at) and watched_at >= reset:
                    video_id = f"{item_id}:{season['number']}:{episode['number']}"
                    result.append(Progress("series", item_id, video_id, 0, 0, True, updated))
    return result


def watchlist_metas(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    metas = {}
    for row in rows:
        media = row.get("movie") or row.get("show") or {}
        item_id = imdb(media)
        if item_id:
            type_ = "movie" if row.get("movie") else "series"
            metas.setdefault((type_, item_id), {"id": item_id, "type": type_,
                                                "name": media.get("title") or item_id})
    return list(metas.values())


def discover_metas(rows: list[Any], type_: str) -> list[dict[str, Any]]:
    """Trending rows are {"watchers", "movie"/"show"}; recommendations are the objects."""
    field = "movie" if type_ == "movie" else "show"
    metas: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        media = row.get(field) if isinstance(row.get(field), dict) else row
        item_id = imdb(media)
        if item_id:
            meta = {"id": item_id, "type": type_, "name": media.get("title") or item_id}
            if isinstance(media.get("year"), int):
                meta["releaseInfo"] = str(media["year"])
            metas.setdefault(item_id, meta)
    return list(metas.values())


def votes(media: object) -> int:
    value = media.get("votes") if isinstance(media, dict) else None
    return value if isinstance(value, int) else 0
