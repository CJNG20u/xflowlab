"""Parse external title links and resolve them through the active profile's providers."""
from __future__ import annotations

import re
from dataclasses import dataclass
from threading import Event

from .addons import AddonClient, AddonError, Json, find_meta
from .db import Addon
from .metadata import MetadataError, MetadataPrefs, TmdbClient

IMDB_ID = r"tt[0-9]{7,12}"
TMDB_ID = r"[1-9][0-9]{0,9}"
URI = re.compile(rf"xflowlab://(movie|series)/(?:(?P<imdb>{IMDB_ID})|tmdb/(?P<tmdb>{TMDB_ID}))")


@dataclass(frozen=True)
class TitleLink:
    type: str
    imdb: str | None
    tmdb: str | None


def parse(uri: str) -> TitleLink | None:
    match = URI.fullmatch(uri)
    if match is None:
        return None
    return TitleLink(match[1], match["imdb"], match["tmdb"])


def resolve(link: TitleLink, addons: list[Addon], client: AddonClient,
            tmdb: TmdbClient, prefs: MetadataPrefs, *, refresh: bool = False,
            cancelled: Event | None = None) -> Json:
    if cancelled is not None and cancelled.is_set():
        return {}
    if link.imdb:
        return find_meta(client, addons, link.type, link.imdb, refresh=refresh)
    assert link.tmdb is not None
    error: AddonError | MetadataError | None = None
    if prefs.tmdb_key:
        try:
            imdb = tmdb.external_imdb_id(prefs.tmdb_key, link.type, link.tmdb)
            if cancelled is not None and cancelled.is_set():
                return {}
            if imdb and re.fullmatch(IMDB_ID, imdb):
                meta = find_meta(client, addons, link.type, imdb, refresh=refresh)
                if meta:
                    return meta
        except (AddonError, MetadataError) as failure:
            error = failure

    if cancelled is not None and cancelled.is_set():
        return {}

    # Some Stremio addons expose metadata and streams under their own TMDB namespace.
    meta = find_meta(client, addons, link.type, f"tmdb:{link.tmdb}", refresh=refresh)
    if meta:
        return meta
    if error is not None:
        raise error
    if not prefs.tmdb_key:
        raise MetadataError("No addon found this TMDB title. You can configure a TMDB key in Settings.")
    return {}
