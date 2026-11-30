"""Optional TMDB enrichment on top of addon metadata (Cinemeta stays the default and fallback).

With a TMDB key (per profile, stored in the 0600 database, never logged or shown in full):

- ``GET /3/find/{imdb id}?external_source=imdb_id`` → TMDB id and kind;
- ``GET /3/movie/{id}`` or ``/3/tv/{id}`` with ``append_to_response`` for images, videos,
  credits/aggregate_credits and release_dates/content_ratings.

Auth: a v3 API key goes in the ``api_key`` query parameter; a longer API Read Access Token goes
in ``Authorization: Bearer``. Both give the same access (TMDB docs).

TMDB only fills what the addon left empty, plus fields addons don't have (TMDB rating, US
certification, directors, companies, collection, trailer). With "Artwork: TMDB first" its
backdrop and logo replace the addon's. Answers are cached on disk for 7 days.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import requests

log = logging.getLogger(__name__)

API = "https://api.themoviedb.org/3"
IMAGES = "https://image.tmdb.org/t/p/"
SETTING = "metadata"  # {"tmdb_key": str, "artwork": "Addon first" | "TMDB first"}
ARTWORK = ("Addon first", "TMDB first")
CACHE_TTL = 7 * 24 * 3600


class MetadataError(Exception):
    pass


@dataclass(frozen=True)
class MetadataPrefs:
    tmdb_key: str = ""
    artwork: str = "Addon first"

    @classmethod
    def load(cls, stored: object) -> MetadataPrefs:
        data = stored if isinstance(stored, dict) else {}
        key = data.get("tmdb_key")
        key = key.strip() if isinstance(key, str) and re.fullmatch(r"[\w.\-]{16,512}",
                                                                    key.strip()) else ""
        return cls(key, data.get("artwork") if data.get("artwork") in ARTWORK else "Addon first")

    def dump(self) -> dict[str, object]:
        return asdict(self)

    @property
    def masked(self) -> str:
        return f"•••• {self.tmdb_key[-4:]}" if self.tmdb_key else "Not set"


def valid_key(key: str) -> bool:
    return bool(re.fullmatch(r"[\w.\-]{16,512}", key.strip()))


def _image(path: object, size: str) -> str:
    return f"{IMAGES}{size}{path}" if isinstance(path, str) and path.startswith("/") else ""


def _logo(images: dict[str, Any]) -> str:
    logos = [logo for logo in images.get("logos") or [] if isinstance(logo, dict)]
    english = [logo for logo in logos if logo.get("iso_639_1") in ("en", None)]
    for logo in english or logos:
        url = _image(logo.get("file_path"), "w500")
        if url:
            return url
    return ""


def _certification(data: dict[str, Any], kind: str) -> str:
    if kind == "movie":
        for country in (data.get("release_dates") or {}).get("results") or []:
            if country.get("iso_3166_1") == "US":
                for release in country.get("release_dates") or []:
                    if release.get("certification"):
                        return str(release["certification"])
    else:
        for rating in (data.get("content_ratings") or {}).get("results") or []:
            if rating.get("iso_3166_1") == "US" and rating.get("rating"):
                return str(rating["rating"])
    return ""


def _trailer(data: dict[str, Any]) -> str:
    videos = [video for video in (data.get("videos") or {}).get("results") or []
              if isinstance(video, dict) and video.get("site") == "YouTube"
              and video.get("type") == "Trailer" and isinstance(video.get("key"), str)]
    videos.sort(key=lambda video: (not video.get("official"), video.get("iso_639_1") != "en"))
    return videos[0]["key"] if videos else ""


def extract(data: dict[str, Any], kind: str) -> dict[str, Any]:
    """Stremio-style fields from a TMDB details answer."""
    credits = data.get("credits") or data.get("aggregate_credits") or {}
    cast = [person.get("name") for person in (credits.get("cast") or [])[:12]
            if isinstance(person, dict) and person.get("name")]
    directors = [person.get("name") for person in credits.get("crew") or []
                 if isinstance(person, dict) and person.get("job") == "Director"]
    if kind == "tv":
        directors = [person.get("name") for person in data.get("created_by") or []
                     if isinstance(person, dict) and person.get("name")]
    rating = data.get("vote_average")
    collection = data.get("belongs_to_collection") or {}
    runtime = data.get("runtime") or next(iter(data.get("episode_run_time") or []), None)
    fields = {
        "background": _image(data.get("backdrop_path"), "original"),
        "poster": _image(data.get("poster_path"), "w500"),
        "logo": _logo(data.get("images") or {}),
        "description": data.get("overview") or "",
        "genres": [genre.get("name") for genre in data.get("genres") or []
                   if isinstance(genre, dict) and genre.get("name")],
        "cast": cast,
        "director": list(dict.fromkeys(directors)),
        "companies": [company.get("name") for company in data.get("production_companies") or []
                      if isinstance(company, dict) and company.get("name")],
        "certification": _certification(data, kind),
        "tmdbRating": f"{rating:.1f}" if isinstance(rating, (int, float)) and rating else "",
        "collection": collection.get("name") if isinstance(collection, dict) else "",
        "trailer": _trailer(data),
        "runtime": f"{runtime} min" if isinstance(runtime, int) and runtime else "",
    }
    return {key: value for key, value in fields.items() if value}


def merge(meta: dict[str, Any], extra: dict[str, Any], artwork: str) -> dict[str, Any]:
    """Addon values win unless empty; artwork follows the artwork preference."""
    merged = dict(meta)
    for key, value in extra.items():
        replace_art = artwork == "TMDB first" and key in ("background", "logo", "poster")
        if replace_art or not merged.get(key):
            merged[key] = value
    return merged


class TmdbClient:
    def __init__(self, cache_dir: Path, session: requests.Session | None = None,
                 clock: Any = time.time) -> None:
        self.cache_dir = cache_dir
        self.session = session or requests.Session()
        self.clock = clock

    def _get(self, key: str, path: str, params: dict[str, str]) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        params = dict(params)
        if len(key) > 40:  # API Read Access Token
            headers["Authorization"] = f"Bearer {key}"
        else:
            params["api_key"] = key
        try:
            response = self.session.get(API + path, params=params, headers=headers, timeout=10)
        except requests.RequestException:
            raise MetadataError("Couldn't reach TMDB.") from None
        if response.status_code == 401:
            raise MetadataError("TMDB rejected the key. Check it in Settings.")
        if not response.ok:
            raise MetadataError(f"TMDB answered HTTP {response.status_code}.")
        try:
            data = response.json()
        except ValueError:
            raise MetadataError("TMDB sent invalid data.") from None
        if not isinstance(data, dict):
            raise MetadataError("TMDB sent invalid data.")
        return data

    def _cache(self, imdb: str) -> Path:
        return self.cache_dir / (hashlib.sha256(imdb.encode()).hexdigest()[:32] + ".json")

    def enrich(self, key: str, type_: str, imdb: str) -> dict[str, Any]:
        """Extra fields for an IMDb id (``tt…``), or {} when TMDB doesn't know it."""
        if not key or not re.fullmatch(r"tt\d+", imdb):
            return {}
        path = self._cache(imdb)
        try:
            cached = json.loads(path.read_text())
            if cached.get("at", 0) + CACHE_TTL > self.clock():
                return cached.get("extra") or {}
        except (OSError, ValueError, AttributeError):
            pass
        found = self._get(key, f"/find/{imdb}", {"external_source": "imdb_id"})
        kind, results = ("movie", found.get("movie_results")) if type_ == "movie" else (
            "tv", found.get("tv_results"))
        extra: dict[str, Any] = {}
        if isinstance(results, list) and results and isinstance(results[0], dict):
            tmdb_id = results[0].get("id")
            append = ("images,videos,credits,release_dates" if kind == "movie"
                      else "images,videos,aggregate_credits,content_ratings")
            details = self._get(key, f"/{kind}/{tmdb_id}", {
                "append_to_response": append, "include_image_language": "en,null"})
            extra = extract(details, kind)
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"at": self.clock(), "extra": extra}))
        except OSError:
            log.debug("Could not cache TMDB data")
        return extra

    def close(self) -> None:
        self.session.close()


def trailer_id(meta: dict[str, Any]) -> str:
    """The YouTube id of a title's trailer: addon ``trailerStreams``/``trailers``, then TMDB."""
    for entry in meta.get("trailerStreams") or []:
        if isinstance(entry, dict) and _youtube_id(entry.get("ytId")):
            return str(entry["ytId"])
    for entry in meta.get("trailers") or []:
        if isinstance(entry, dict) and entry.get("type", "Trailer") == "Trailer" \
                and _youtube_id(entry.get("source")):
            return str(entry["source"])
    return str(meta["trailer"]) if _youtube_id(meta.get("trailer")) else ""


def _youtube_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", value) is not None
