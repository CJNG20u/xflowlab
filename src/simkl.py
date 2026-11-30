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

import logging
import re
from dataclasses import asdict, dataclass
from time import monotonic, time
from typing import Any

import requests

from .app_info import VERSION
from .db import ProfileData, Progress

log = logging.getLogger(__name__)

API = "https://api.simkl.com"
SETTING = "simkl"  # {"client_id", "access_token", "refresh_token", "expires_at"}
CACHE = "simkl_snapshot"  # {"activities": str, "progress": [Progress dicts]}
APP_NAME = "xcinemalab"
SCOPE = "media:read media:write"
CLIENT_ID = re.compile(r"[A-Za-z0-9_-]{16,128}")
IMDB = re.compile(r"tt[0-9]+")


class SimklError(Exception):
    pass


@dataclass(frozen=True)
class Account:
    client_id: str = ""
    access_token: str = ""
    refresh_token: str = ""
    expires_at: float = 0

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
                   str(data.get("refresh_token") or ""), expires)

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
            return self.account(client_id, response.json(), "")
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
        profile.set_setting(SETTING, fresh.dump())
        return fresh

    # -- API ----------------------------------------------------------------- #

    def call(self, profile: ProfileData, method: str, path: str,
             params: dict[str, str] | None = None, body: Any = None) -> Any:
        account = Account.load(profile.get_setting(SETTING))
        if not account.signed_in:
            raise SimklError("Sign in to Simkl first.")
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
        if not 200 <= response.status_code < 300:
            raise SimklError(f"Simkl returned HTTP {response.status_code}.")
        try:
            return response.json() if response.content else {}
        except ValueError:
            raise SimklError("Simkl returned invalid data.") from None

    def sync(self, profile: ProfileData) -> bool:
        """Pull watched history when Simkl's activity stamp changed. True if anything did."""
        if not Account.load(profile.get_setting(SETTING)).signed_in:
            return False
        activities = self.call(profile, "GET", "/sync/activities")
        stamp = str(activities.get("all") or "") if isinstance(activities, dict) else ""
        stored = profile.get_setting(CACHE)
        cache = stored if isinstance(stored, dict) else {}
        if stamp and stamp == cache.get("activities"):
            return False
        items = self.call(profile, "GET", "/sync/all-items/all/all", {
            "extended": "full", "episode_watched_at": "yes", "include_all_episodes": "yes"})
        progress = watched_progress(items if isinstance(items, dict) else {})
        snapshot = {"activities": stamp, "progress": [asdict(item) for item in progress]}
        if snapshot == cache:
            return False
        profile.set_setting(CACHE, snapshot)
        return True

    def push_watched(self, profile: ProfileData, item: Progress) -> bool:
        """Add one finished movie or episode to Simkl history. False when not signed in."""
        body = history_body(item)
        if body is None or not Account.load(profile.get_setting(SETTING)).signed_in:
            return False
        answer = self.call(profile, "POST", "/sync/history", body=body)
        missing = answer.get("not_found") if isinstance(answer, dict) else None
        if isinstance(missing, dict) and any(missing.get(key) for key in missing):
            log.info("Simkl didn't recognise %s", item.meta_id)
        return True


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


def cached_progress(profile: ProfileData) -> list[Progress]:
    if not Account.load(profile.get_setting(SETTING)).signed_in:
        return []
    stored = profile.get_setting(CACHE)
    rows = stored.get("progress") if isinstance(stored, dict) else None
    result = []
    for row in rows or []:
        try:
            result.append(Progress(**row))
        except TypeError:
            continue
    return result
