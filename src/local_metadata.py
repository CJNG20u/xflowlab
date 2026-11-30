"""Small Kodi-style local metadata and artwork sidecars."""
from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree

NFO_LIMIT = 128 * 1024
IMAGE_SUFFIXES = ("jpg", "jpeg", "png", "webp")
IMAGE_FIELDS = {"poster": "poster", "background": "fanart", "logo": "logo"}
NFO_FIELDS = {"title": "name", "plot": "description", "year": "releaseInfo",
              "mpaa": "certification", "aired": "released"}


def read_nfo(paths: list[Path], kind: str, allowed: Callable[[str], bool]) -> dict[str, str]:
    for path in paths:
        if not path.is_file() or not allowed(str(path)):
            continue
        try:
            with path.open("rb") as stream:
                data = stream.read(NFO_LIMIT + 1)
            if len(data) > NFO_LIMIT or b"<!doctype" in data.lower():
                continue
            root = ElementTree.fromstring(data)
        except (OSError, ElementTree.ParseError):
            continue
        if root.tag != kind:
            continue
        meta = {field: value.strip() for tag, field in NFO_FIELDS.items()
                if (value := root.findtext(tag)) and value.strip()}
        imdb = root.findtext("./uniqueid[@type='imdb']") or root.findtext("imdbid") or ""
        if re.fullmatch(r"tt[0-9]+", imdb):
            meta["imdb_id"] = imdb
        return meta
    return {}


def artwork(directory: Path, stem: str, generic: bool,
            allowed: Callable[[str], bool]) -> dict[str, Path]:
    output = {}
    for field, name in IMAGE_FIELDS.items():
        bases = [f"{stem}-{name}"] if stem else []
        if generic:
            bases.append(name)
        candidates = (directory / f"{base}.{extension}"
                      for base in bases for extension in IMAGE_SUFFIXES)
        match = next((path for path in candidates if path.is_file() and allowed(str(path))), None)
        if match is not None:
            output[field] = match
    return output


def series_directory(video: Path) -> Path:
    parent = video.parent
    return parent.parent if re.fullmatch(r"(season|series)[ ._-]*0*[0-9]+",
                                          parent.name, re.IGNORECASE) else parent
