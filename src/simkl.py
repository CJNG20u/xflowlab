"""Simkl watch-history sync with a client ID each user registers themselves (no secret).

Simkl apps are free to register at https://simkl.com/settings/developer/ — registered as
"TV, devices & command line" they have no client secret, so the client ID (public by design)
is all xCinemaLab needs. It is stored per profile; nothing is built into the package.

API (AUTH V2, https://api.simkl.org):
- Device sign-in: ``POST /oauth2/device`` (client_id, scope) → user_code, verification_uri,
  interval, expires_in; poll ``POST /oauth2/token`` (grant_type device_code). Errors are
  ``authorization_pending``, ``slow_down`` (+5 s), ``expired_token``, ``invalid_client``.
- Refresh: ``POST /oauth2/token`` grant_type=refresh_token (access 7 days, refresh 180 days).
- Every call carries ``client_id``, ``app-name`` and ``app-version`` and a User-Agent.
- Pull: ``GET /sync/activities`` first; ``GET /sync/all-items/all/all`` only when it changed.
- Push: ``POST /sync/history`` with IMDb ids.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import asdict, dataclass, field as dataclass_field, replace
from time import monotonic, time
from typing import Any

import requests

from .app_info import VERSION
from .db import ProfileData, Progress
from . import sync_queue

API = "https://api.simkl.com"
SETTING = "simkl"  # {"client_id", "access_token", "refresh_token", "expires_at"}
QUEUE = "simkl_history_queue"
STATUS = "simkl_sync_status"
CACHE = "simkl_snapshot"  # {"activities": str, "progress": [Progress dicts]}
APP_NAME = "xcinemalab"
SCOPE = "media:read media:write"
CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{16,128}")
IMDB = re.compile(r"tt[0-9]+")


class SimklError(Exception):
    pass


@dataclass(frozen=True)
class Account:
    client_id: str = dataclass_field(default="", repr=False)
    access_token: str = dataclass_field(default="", repr=False)
    refresh_token: str = dataclass_field(default="", repr=False)
    expires_at: float = 0
    session_id: str = ""

    @classmethod
    def load(cls, stored: object) -> Account:
        data = stored if isinstance(stored, dict) else {}
        client_id = str(data.get("client_id") or "")
        if not CLIENT_ID.fullmatch(client_id):
            return cls()
        try:
            expires = float(data.get("expires_at") or 0)
        except (TypeError, ValueError):
            expires = 0
        return cls(client_id, str(data.get("access_token") or ""),
                   str(data.get("refresh_token") or ""), expires, str(data.get("session_id") or ""))

    def dump(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def signed_in(self) -> bool:
        return bool(self.client_id and self.access_token)

    @property
    def masked(self) -> str:
        return f"•••• {self.client_id[-4:]}" if self.client_id else "Not set"


@dataclass(frozen=True)
class Device:
    device_code: str
    user_code: str
    url: str
    qr_url: str
    interval: float
    deadline: float


def valid_client_id(value: str) -> bool:
    return CLIENT_ID.fullmatch(value.strip()) is not None


class SimklClient:
    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session or requests.Session()
        self.cooldown: dict[tuple[str, str], float] = {}

    def close(self) -> None:
        self.session.close()

    @staticmethod
    def params(client_id: str) -> dict[str, str]:
        return {"client_id": client_id, "app-name": APP_NAME, "app-version": VERSION}

    @staticmethod
    def headers(token: str = "") -> dict[str, str]:
        headers = {"User-Agent": f"{APP_NAME}/{VERSION}"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def form(self, path: str, client_id: str, data: dict[str, str]) -> requests.Response:
        try:
            return self.session.post(API + path, data={"client_id": client_id, **data},
                                     headers=self.headers(), timeout=10, allow_redirects=False)
        except requests.RequestException:
            raise SimklError("Could not reach Simkl.") from None

    @staticmethod
    def error(response: requests.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            return ""
        return str(data.get("error") or "") if isinstance(data, dict) else ""

    # -- sign-in ------------------------------------------------------------- #

    def device_code(self, client_id: str) -> Device:
        response = self.form("/oauth2/device", client_id, {"scope": SCOPE})
        if response.status_code == 401:
            raise SimklError("Simkl doesn't know that client ID. Check it in your Simkl "
                             "developer settings (app type: TV, devices & command line).")
        if not response.ok:
            raise SimklError(f"Simkl returned HTTP {response.status_code}.")
        data = response.json()
        try:
            url = str(data["verification_uri"])
            return Device(str(data["device_code"]), str(data["user_code"]), url,
                          str(data.get("verification_uri_complete") or url),
                          float(data.get("interval") or 5),
                          monotonic() + float(data.get("expires_in") or 900))
        except (KeyError, TypeError, ValueError):
            raise SimklError("Simkl sent an unexpected answer.") from None

    def poll(self, client_id: str, device: Device) -> Account | float:
        """An account once approved, otherwise the seconds to wait before polling again."""
        response = self.form("/oauth2/token", client_id, {
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device.device_code})
        if response.ok:
            return replace(self.account(client_id, response.json(), ""),
                           session_id=secrets.token_hex(8))
        error = self.error(response)
        if error == "authorization_pending":
            return device.interval
        if error == "slow_down":
            return device.interval + 5
        if error == "expired_token":
            raise SimklError("The Simkl code expired. Try again.")
        if response.status_code == 401:
            raise SimklError("Simkl doesn't accept this client ID.")
        raise SimklError(f"Simkl returned HTTP {response.status_code}.")

    @staticmethod
    def account(client_id: str, data: object, previous_refresh: str) -> Account:
        if not isinstance(data, dict) or not data.get("access_token"):
            raise SimklError("Simkl sent an unexpected answer.")
        try:
            lifetime = float(data.get("expires_in") or 7 * 86400)
        except (TypeError, ValueError):
            lifetime = 7 * 86400
        return Account(client_id, str(data["access_token"]),
                       str(data.get("refresh_token") or previous_refresh), time() + lifetime)

    def refresh(self, profile: ProfileData, account: Account) -> Account:
        if not account.refresh_token:
            raise SimklError("Simkl sign-in expired. Sign in again in Settings.")
        response = self.form("/oauth2/token", account.client_id, {
            "grant_type": "refresh_token", "refresh_token": account.refresh_token})
        if not response.ok:
            raise SimklError("Simkl sign-in expired. Sign in again in Settings.")
        fresh = self.account(account.client_id, response.json(), account.refresh_token)
        fresh = replace(fresh, session_id=account.session_id)
        stored = profile.get_setting(SETTING)
        if Account.load(stored) != account or not profile.set_settings(
                {SETTING: fresh.dump()}, checked_key=SETTING, expected=stored):
            raise SimklError("The Simkl account changed. Try again.")
        return fresh

    # -- API ----------------------------------------------------------------- #

    def call(self, profile: ProfileData, method: str, path: str,
             params: dict[str, str] | None = None, body: Any = None, *,
             scope: tuple[str, str] | None = None) -> Any:
        account = Account.load(profile.get_setting(SETTING))
        if not account.signed_in:
            raise SimklError("Sign in to Simkl first.")
        if scope is not None and scope != account_scope(account):
            raise SimklError("The Simkl account changed. Try again.")
        key = account_scope(account)
        if self.cooldown.get(key, 0) > monotonic():
            raise SimklError("Simkl rate limit reached. Try again later.")
        self.cooldown.pop(key, None)
        if account.expires_at <= time() + 60:
            account = self.refresh(profile, account)
        for attempt in range(2):
            try:
                response = self.session.request(
                    method, API + path, params={**self.params(account.client_id),
                                                **(params or {})},
                    json=body, headers=self.headers(account.access_token), timeout=20,
                    allow_redirects=False)
            except requests.RequestException:
                raise SimklError("Could not reach Simkl.") from None
            if response.status_code == 401 and attempt == 0:
                account = self.refresh(profile, account)
                continue
            break
        if response.status_code == 429:
            try:
                delay = int(response.headers.get("Retry-After", "60"))
            except (AttributeError, ValueError):
                delay = 60
            self.cooldown[key] = monotonic() + min(3600, max(1, delay))
            if len(self.cooldown) > 32:
                del self.cooldown[next(iter(self.cooldown))]
            raise SimklError("Simkl rate limit reached. Try again later.")
        if not 200 <= response.status_code < 300:
            raise SimklError(f"Simkl returned HTTP {response.status_code}.")
        try:
            return response.json() if response.content else {}
        except ValueError:
            raise SimklError("Simkl returned invalid data.") from None

    def sync(self, profile: ProfileData, *, resume: bool = False) -> bool:
        """Pull watched history when Simkl's activity stamp changed. True if anything did."""
        identity = Account.load(profile.get_setting(SETTING))
        if not identity.signed_in:
            return False
        scope = account_scope(identity)
        activities = self.call(profile, "GET", "/sync/activities", scope=scope)
        stamp = str(activities.get("all") or "") if isinstance(activities, dict) else ""
        stored = profile.get_setting(CACHE)
        cache = stored if isinstance(stored, dict) else {}
        stamp_matches = stamp and stamp == cache.get("activities")
        if stamp_matches and not resume:
            sent, _ = self.flush(profile, scope=scope)
            return bool(sent)
        if not stamp_matches:
            items = self.call(profile, "GET", "/sync/all-items/all/all", {
                "extended": "full", "episode_watched_at": "yes", "include_all_episodes": "yes"},
                scope=scope)
            progress = watched_progress(items if isinstance(items, dict) else {})
            cache = {**cache, "activities": stamp, "progress": [asdict(item) for item in progress],
                     "watchlist": watchlist_metas(items)}
        if resume:
            try:
                playback = self.call(profile, "GET", "/sync/playback", scope=scope)
            except SimklError:
                playback = None
            if playback is not None:
                cache = {**cache, "resume": [asdict(item) for item in parse_playback(
                    playback, profile.list_progress())]}
        current = profile.get_setting(SETTING)
        account = Account.load(current)
        if not account.signed_in or account.session_id != identity.session_id or (
                account.client_id != identity.client_id):
            return False
        changed = cache != stored and profile.set_settings(
            {CACHE: cache}, checked_key=SETTING, expected=current)
        sent, _ = self.flush(profile, scope=scope)
        return changed or bool(sent)

    def push_watched(self, profile: ProfileData, item: Progress, *, remove: bool = False,
                     scope: tuple[str, str] | None = None) -> bool:
        """Add one finished movie or episode to Simkl history. False when not signed in."""
        body = history_body(replace(item, updated_at="") if remove else item)
        if body is None or not Account.load(profile.get_setting(SETTING)).signed_in:
            return False
        resource = "/sync/history/remove" if remove else "/sync/history"
        answer = self.call(profile, "POST", resource, body=body, scope=scope)
        missing = answer.get("not_found") if isinstance(answer, dict) else None
        if isinstance(missing, dict) and any(missing.get(key) for key in missing):
            raise SimklError("Simkl could not find this title.")
        return True


    def queue_history(self, profile: ProfileData, item: Progress) -> tuple[int, int]:
        stored = profile.get_setting(SETTING)
        account = Account.load(stored)
        if history_body(item) is None or not account.signed_in:
            return 0, 0
        current = profile.get_setting(QUEUE)
        known = sync_queue.record(profile.get_setting(CACHE), item)
        pending = any((queued.type, queued.meta_id, queued.video_id) ==
                      (item.type, item.meta_id, item.video_id)
                      for entry in sync_queue.load(current)
                      if (queued := sync_queue.progress(entry)))
        if not pending and known is not None and known.watched == item.watched:
            return 0, len(sync_queue.load(current))
        entries = sync_queue.add(current, "watched" if item.watched else "unwatched", item)
        if not profile.set_settings({QUEUE: entries}, checked_key=SETTING, expected=stored):
            return 0, 0
        return self.flush(profile, scope=account_scope(account))

    def flush(self, profile: ProfileData, *, scope: tuple[str, str]) -> tuple[int, int]:
        def save(entries: list[dict[str, Any]]) -> bool:
            stored = profile.get_setting(SETTING)
            account = Account.load(stored)
            return account.signed_in and account_scope(account) == scope and profile.set_settings(
                {QUEUE: entries}, checked_key=SETTING, expected=stored)

        def send(item: Progress, remove: bool) -> None:
            snapshot = profile.get_setting(CACHE)
            known = sync_queue.record(snapshot, item)
            if known is not None and (known.watched != remove or
                    sync_queue.updated(known) > sync_queue.updated(item)):
                return
            if not self.push_watched(profile, item, remove=remove, scope=scope):
                raise SimklError("The Simkl account changed. Try again.")
            stored = profile.get_setting(SETTING)
            if account_scope(Account.load(stored)) == scope:
                profile.set_settings({CACHE: sync_queue.record_delivery(
                    snapshot, replace(item, watched=not remove))},
                    checked_key=SETTING, expected=stored)

        return sync_queue.drain(profile, QUEUE, send, SimklError, persist=save)

    def scrobble(self, profile: ProfileData, event: str, item: Progress) -> None:
        if not Account.load(profile.get_setting(SETTING)).signed_in or not item.duration_s:
            return
        body = history_body(replace(item, updated_at=""))
        if body is None:
            return
        percent = min(100, max(0, round(item.position_s / item.duration_s * 100, 2)))
        if event != "start" and percent < 1:
            return
        if event == "stop" and percent >= 80:
            event = "pause"  # Match the app's watched threshold; pause only saves position.
        if "movies" in body:
            media = {"movie": body["movies"][0]}
        else:
            show = body["shows"][0]
            season = show["seasons"][0]
            media = {"show": {"ids": show["ids"]},
                     "episode": {"season": season["number"],
                                 "number": season["episodes"][0]["number"]}}
        self.call(profile, "POST", f"/scrobble/{event}", body={**media, "progress": percent})

def account_scope(account: Account) -> tuple[str, str]:
    return account.client_id, account.session_id


def save_account(profile: ProfileData, account: Account) -> None:
    current = Account.load(profile.get_setting(SETTING))
    values: dict[str, object] = {SETTING: account.dump()}
    if (current.client_id, current.signed_in, current.session_id) != (
            account.client_id, account.signed_in, account.session_id):
        values.update({CACHE: {}, QUEUE: [], STATUS: {}})
    profile.set_settings(values)


def history_body(item: Progress) -> dict[str, Any] | None:
    if not IMDB.fullmatch(item.meta_id):
        return None
    watched_at = item.updated_at or None
    if item.type == "movie":
        movie: dict[str, Any] = {"ids": {"imdb": item.meta_id}}
        if watched_at:
            movie["watched_at"] = watched_at
        return {"movies": [movie]}
    match = re.fullmatch(re.escape(item.meta_id) + r":([0-9]+):([0-9]+)", item.video_id)
    if item.type != "series" or not match:
        return None
    episode: dict[str, Any] = {"number": int(match.group(2))}
    if watched_at:
        episode["watched_at"] = watched_at
    return {"shows": [{"ids": {"imdb": item.meta_id},
                       "seasons": [{"number": int(match.group(1)), "episodes": [episode]}]}]}


def watched_progress(items: dict[str, Any]) -> list[Progress]:
    """Watched movies and episodes from ``/sync/all-items`` (anime with an IMDb id included)."""
    result: list[Progress] = []
    for row in items.get("movies") or []:
        if not isinstance(row, dict):
            continue
        movie = row.get("movie") or {}
        item_id = (movie.get("ids") or {}).get("imdb") if isinstance(movie, dict) else None
        watched_at = row.get("last_watched_at")
        if row.get("status") == "completed" and isinstance(item_id, str) \
                and IMDB.fullmatch(item_id) and isinstance(watched_at, str):
            result.append(Progress("movie", item_id, "", 0, 0, True, watched_at))
    for key in ("shows", "anime"):
        for row in items.get(key) or []:
            if not isinstance(row, dict):
                continue
            show = row.get("show") or {}
            item_id = (show.get("ids") or {}).get("imdb") if isinstance(show, dict) else None
            if not (isinstance(item_id, str) and IMDB.fullmatch(item_id)):
                continue
            fallback = row.get("last_watched_at") if isinstance(row.get("last_watched_at"),
                                                                str) else ""
            for season in row.get("seasons") or []:
                if not isinstance(season, dict) or not isinstance(season.get("number"), int):
                    continue
                for episode in season.get("episodes") or []:
                    if not isinstance(episode, dict) or not isinstance(episode.get("number"),
                                                                       int):
                        continue
                    watched_at = episode.get("watched_at") or fallback
                    if isinstance(watched_at, str) and watched_at:
                        result.append(Progress(
                            "series", item_id,
                            f"{item_id}:{season['number']}:{episode['number']}",
                            0, 0, True, watched_at))
    return result


def watchlist_metas(items: object) -> list[dict[str, Any]]:
    if not isinstance(items, dict):
        return []
    output = {}
    for group, field, type_ in (("movies", "movie", "movie"), ("shows", "show", "series"),
                                ("anime", "show", "series")):
        for row in items.get(group) or []:
            if not isinstance(row, dict) or row.get("status") != "plantowatch":
                continue
            item = row.get(field)
            if not isinstance(item, dict) or not isinstance(item.get("ids"), dict):
                continue
            item_id = item["ids"].get("imdb", "")
            if isinstance(item_id, str) and IMDB.fullmatch(item_id):
                output.setdefault((type_, item_id), {"id": item_id, "type": type_,
                                                     "name": item.get("title") or item_id})
    return list(output.values())


def parse_playback(data: object, local: list[Progress]) -> list[Progress]:
    from .trakt import playback_progress, progress_key

    if isinstance(data, dict):
        rows = [row for group in ("movies", "shows", "episodes", "anime")
                for row in (data.get(group) or []) if isinstance(row, dict)]
    elif isinstance(data, list):
        rows = [row for row in data if isinstance(row, dict)]
    else:
        return []
    cleaned = []
    for row in rows:
        if "paused_at" not in row and isinstance(row.get("updated_at"), str):
            row = {**row, "paused_at": row["updated_at"]}
        cleaned.append(row)
    return playback_progress(cleaned, {progress_key(item): item.duration_s for item in local})


def cached_watchlist(profile: ProfileData) -> list[dict[str, Any]]:
    if not Account.load(profile.get_setting(SETTING)).signed_in:
        return []
    cached = profile.get_setting(CACHE)
    rows = cached.get("watchlist") if isinstance(cached, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def cached_progress(profile: ProfileData) -> list[Progress]:
    if not Account.load(profile.get_setting(SETTING)).signed_in:
        return []
    stored = profile.get_setting(CACHE)
    rows = [*(stored.get("progress") or []), *(stored.get("resume") or [])] \
        if isinstance(stored, dict) else []
    result = []
    for row in rows or []:
        try:
            result.append(Progress(**row))
        except TypeError:
            continue
    return result
