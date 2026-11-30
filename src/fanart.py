"""Fanart.tv image selection by artwork type and language."""
from __future__ import annotations

import hashlib
import re
import time
from threading import Lock
from typing import Any
from urllib.parse import urlsplit

import requests

from .db import ProfileData
from .metadata import MetadataError

API = "https://webservice.fanart.tv/v3.2"
CACHE = "fanart_artwork"
TTL = 7 * 24 * 3600
CACHE_LIMIT = 256
FIELDS = {
    "movie": {"logo": ("hdmovielogo", "movielogo"),
              "poster": ("movieposter",), "background": ("moviebackground",)},
    "series": {"logo": ("hdtvlogo", "clearlogo"),
               "poster": ("tvposter",), "background": ("showbackground",)},
}


def valid_key(key: str) -> bool:
    return re.fullmatch(r"[A-Za-z0-9_-]{16,128}", key.strip()) is not None


def image_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme == "https" and parts.netloc == "assets.fanart.tv" and parts.path:
            return value
    except ValueError:
        pass
    return ""


def extract(data: dict[str, Any], type_: str, language: str) -> dict[str, str]:
    languages = list(dict.fromkeys((language, "00", "en")))
    artwork = {}
    for field, keys in FIELDS[type_].items():
        candidates = []
        for quality, key in enumerate(keys):
            raw = data.get(key)
            for item in raw if isinstance(raw, list) else ():
                if not isinstance(item, dict):
                    continue
                url = image_url(item.get("url"))
                lang = item.get("lang") or "00"
                if not url or lang not in languages:
                    continue
                try:
                    votes = int(item.get("likes") or 0)
                except (ValueError, TypeError):
                    votes = 0
                candidates.append((languages.index(lang), quality, -votes, url))
        if candidates:
            artwork[field] = min(candidates)[-1]
    return artwork


class FanartClient:
    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session if session is not None else requests.Session()
        self.lock = Lock()

    def close(self) -> None:
        self.session.close()

    def clear_cache(self, profile: ProfileData) -> None:
        with self.lock:
            profile.set_setting(CACHE, {})

    def artwork(self, profile: ProfileData, key: str, type_: str, imdb: str,
                language: str, personal_key: str = "") -> dict[str, str]:
        if not key or type_ not in FIELDS or not re.fullmatch(r"tt[0-9]+", imdb):
            return {}
        auth = hashlib.sha256(f"{key}:{personal_key}".encode()).hexdigest()[:16]
        cache_key = f"{auth}:{language}:{type_}:{imdb}"
        cached = profile.get_setting(CACHE)
        entry = cached.get(cache_key) if isinstance(cached, dict) else None
        if isinstance(entry, dict) and type(entry.get("at")) in (int, float) \
                and 0 <= time.time() - entry["at"] < TTL and isinstance(entry.get("art"), dict):
            return {field: url for field, raw in entry["art"].items()
                    if field in FIELDS[type_] and (url := image_url(raw))}

        result = extract(self.fetch(key, type_, imdb, personal_key), type_, language)
        with self.lock:
            cached = profile.get_setting(CACHE)
            cache = cached if isinstance(cached, dict) else {}
            cache.pop(cache_key, None)
            cache[cache_key] = {"at": time.time(), "art": result}
            profile.set_setting(CACHE, dict(list(cache.items())[-CACHE_LIMIT:]))
        return result

    def test_connection(self, key: str, personal_key: str = "") -> None:
        # Use a known movie and require a successful response for connection testing.
        self.fetch(key, "movie", "tt0133093", personal_key, allow_missing=False)

    def fetch(self, key: str, type_: str, imdb: str, personal_key: str,
              *, allow_missing: bool = True) -> dict[str, Any]:
        resource = "movies" if type_ == "movie" else "tv"
        headers = {"api-key": key}
        if personal_key:
            headers["client-key"] = personal_key
        try:
            response = self.session.get(f"{API}/{resource}/{imdb}", params={"source": "imdb"},
                                        headers=headers, timeout=6, allow_redirects=False)
        except requests.RequestException:
            raise MetadataError("Could not reach Fanart.tv.") from None
        if response.status_code == 404 and allow_missing:
            data = {}
        elif response.status_code != 200:
            raise MetadataError(f"Fanart.tv returned HTTP {response.status_code}.")
        else:
            try:
                data = response.json()
            except ValueError:
                raise MetadataError("Fanart.tv returned invalid artwork.") from None
            if not isinstance(data, dict):
                raise MetadataError("Fanart.tv returned invalid artwork.")
        return data
