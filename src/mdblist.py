"""Optional MDBList title ratings. External I/O belongs on the browse worker."""
from __future__ import annotations

import hashlib
import re
import time
from dataclasses import asdict, dataclass, field
from threading import Lock
from typing import Callable

import requests

from .db import ProfileData

API = "https://api.mdblist.com"
SETTING = "mdblist"
CACHE = "mdblist_ratings"
TTL = 7 * 24 * 3600
STALE_TTL = 30 * 24 * 3600
CACHE_LIMIT = 256
PROVIDERS = {"tomatoes": "Rotten Tomatoes", "metacritic": "Metacritic",
             "letterboxd": "Letterboxd"}


class RatingsError(Exception):
    pass


def valid_key(value: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_\-]{8,128}", value.strip()) is not None


@dataclass(frozen=True)
class RatingsPrefs:
    api_key: str = field(default="", repr=False)
    hero: bool = True
    details: bool = True

    @classmethod
    def load(cls, stored: object) -> RatingsPrefs:
        data = stored if isinstance(stored, dict) else {}
        key = data.get("api_key")
        return cls(key.strip() if isinstance(key, str) and valid_key(key) else "",
                   data.get("hero") is not False, data.get("details") is not False)

    def dump(self) -> dict[str, object]:
        return asdict(self)

    @property
    def masked(self) -> str:
        return f"•••• {self.api_key[-4:]}" if self.api_key else "Not set"


def score(value: object) -> bool:
    return type(value) in (int, float) and 0 <= value <= 100


def extract(payload: object) -> dict[str, float]:
    if not isinstance(payload, dict) or not isinstance(payload.get("ratings"), list):
        raise RatingsError("MDBList returned invalid ratings.")
    ratings = {}
    for entry in payload["ratings"]:
        if isinstance(entry, dict):
            source, value = entry.get("source"), entry.get("score")
            if isinstance(source, str) and source in PROVIDERS and score(value):
                ratings.setdefault(source, float(value))
    return ratings


def rating_line(ratings: dict[str, float]) -> str:
    parts = []
    for key, label in PROVIDERS.items():
        if key in ratings:
            value = ratings[key]
            value_text = {"tomatoes": f"{value:g}%",
                          "metacritic": f"{value:g}/100",
                          "letterboxd": f"{value / 20:g}/5"}[key]
            parts.append(f"{label} {value_text}")
    return " · ".join(parts)


class MDBListClient:
    def __init__(self, session: requests.Session | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.session = session if session is not None else requests.Session()
        self.clock = clock
        self.lock = Lock()
        self.cooldown: dict[str, tuple[float, str]] = {}

    def close(self) -> None:
        self.session.close()

    @staticmethod
    def cache(profile: ProfileData) -> dict:
        stored = profile.get_setting(CACHE)
        return stored if isinstance(stored, dict) else {}

    def clear_cache(self, profile: ProfileData) -> None:
        with self.lock:
            profile.set_setting(CACHE, {})

    def ratings(self, profile: ProfileData, api_key: str, type_: str, imdb: str
                ) -> dict[str, float]:
        kind = {"movie": "movie", "series": "show"}.get(type_)
        if not api_key or kind is None or not re.fullmatch(r"tt[0-9]+", imdb):
            return {}
        identity = f"{kind}:{imdb}"
        stored = self.cache(profile).get(identity)
        now = self.clock()
        stale = None
        if isinstance(stored, dict):
            at, ratings = stored.get("at"), stored.get("ratings")
            if isinstance(at, (float, int)) and 0 <= now - at < STALE_TTL \
                    and isinstance(ratings, dict):
                stale = {k: float(v) for k, v in ratings.items() if k in PROVIDERS and score(v)}
                if now - at < (TTL if stale else 24 * 3600):
                    return stale
        auth = hashlib.sha256(api_key.encode()).hexdigest()
        try:
            ratings = self.fetch(api_key, auth, kind, imdb)
        except RatingsError:
            if stale is not None:
                return stale
            raise
        with self.lock:
            cache = self.cache(profile)
            cache.pop(identity, None)
            cache[identity] = {"at": self.clock(), "ratings": ratings}
            profile.set_setting(CACHE, dict(list(cache.items())[-CACHE_LIMIT:]))
        return ratings

    def test_connection(self, api_key: str) -> None:
        auth = hashlib.sha256(api_key.encode()).hexdigest()
        self.fetch(api_key, auth, "movie", "tt0133093", allow_missing=False)

    def fetch(self, api_key: str, auth: str, kind: str, imdb: str,
              *, allow_missing: bool = True) -> dict[str, float]:
        now = self.clock()
        with self.lock:
            until, message = self.cooldown.get(auth, (0, ""))
            if now < until:
                raise RatingsError(message)
            self.cooldown.pop(auth, None)
        try:
            response = self.session.get(f"{API}/imdb/{kind}/{imdb}",
                                        params={"apikey": api_key}, timeout=6,
                                        allow_redirects=False)
        except requests.RequestException:
            raise RatingsError("Could not reach MDBList.") from None
        if response.status_code in (401, 403, 429):
            self.reject(auth, response)
        if response.status_code == 404 and allow_missing:
            return {}
        if response.status_code != 200:
            raise RatingsError(f"MDBList returned HTTP {response.status_code}.")
        try:
            return extract(response.json())
        except ValueError:
            raise RatingsError("MDBList returned invalid ratings.") from None

    def reject(self, auth: str, response: requests.Response) -> None:
        now = self.clock()
        if response.status_code == 429:
            message = "MDBList rate limit reached."
            try:
                delay = int(response.headers["Retry-After"])
            except (KeyError, ValueError):
                try:
                    delay = int(response.headers["X-RateLimit-Reset"]) - int(now)
                except (KeyError, ValueError):
                    delay = 60
            delay = max(1, min(86400, delay))
        else:
            message, delay = "MDBList rejected the API key. Check it in Settings.", 300
        with self.lock:
            self.cooldown[auth] = (now + delay, message)
            if len(self.cooldown) > 16:
                del self.cooldown[next(iter(self.cooldown))]
        raise RatingsError(message)
