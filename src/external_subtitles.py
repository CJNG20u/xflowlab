"""External subtitles: Stremio ``subtitles`` resources, local files, ranking and a disk cache.

- Addons that declare the ``subtitles`` resource (e.g. OpenSubtitles v3) answer
  ``GET {base}/subtitles/{type}/{id}.json`` with ``{"subtitles": [{"id", "url", "lang"}]}``.
- Local SRT/ASS/SSA/VTT files come from ~/Subtitles and the Downloads folder (newest first).
- Downloads go to ``~/.cache/xcinemalab/subtitles`` (size-limited) and are added to mpv with
  ``sub-add``; the styling settings still apply to them.

Language codes are compared loosely (``en``/``eng``/``English``). Hearing-impaired and forced
flags are only set when the addon's id/name says so; otherwise they are unknown (False).
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit

import requests

from .http_client import ResourceSession

log = logging.getLogger(__name__)

SETTING = "subtitle_prefs"
SERIES_SETTING = "series_subtitles"
EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt", ".sub")
MAX_BYTES = 5 * 1024 * 1024
CACHE_LIMIT = 200 * 1024 * 1024
HI_MODES = ("Any", "Prefer", "Avoid")

# ISO 639-1 / 639-2 (T and B) / English names for the languages people usually pick.
LANGUAGES = {
    "en": ("eng", "english"), "es": ("spa", "spanish", "español", "espanol"),
    "fr": ("fra", "fre", "french"), "de": ("deu", "ger", "german"),
    "it": ("ita", "italian"), "pt": ("por", "portuguese", "pob", "pt-br"),
    "nl": ("nld", "dut", "dutch"), "ru": ("rus", "russian"), "ja": ("jpn", "japanese"),
    "ko": ("kor", "korean"), "zh": ("zho", "chi", "chinese"), "ar": ("ara", "arabic"),
    "pl": ("pol", "polish"), "tr": ("tur", "turkish"), "sv": ("swe", "swedish"),
    "da": ("dan", "danish"), "no": ("nor", "nob", "norwegian"), "fi": ("fin", "finnish"),
    "el": ("ell", "gre", "greek"), "he": ("heb", "hebrew"), "hi": ("hin", "hindi"),
    "ro": ("ron", "rum", "romanian"), "cs": ("ces", "cze", "czech"),
    "hu": ("hun", "hungarian"), "uk": ("ukr", "ukrainian"), "vi": ("vie", "vietnamese"),
    "th": ("tha", "thai"), "id": ("ind", "indonesian"), "ms": ("msa", "may", "malay"),
}
NAMES = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "it": "Italian",
         "pt": "Portuguese", "nl": "Dutch", "ru": "Russian", "ja": "Japanese", "ko": "Korean",
         "zh": "Chinese", "ar": "Arabic", "pl": "Polish", "tr": "Turkish", "sv": "Swedish",
         "da": "Danish", "no": "Norwegian", "fi": "Finnish", "el": "Greek", "he": "Hebrew",
         "hi": "Hindi", "ro": "Romanian", "cs": "Czech", "hu": "Hungarian",
         "uk": "Ukrainian", "vi": "Vietnamese", "th": "Thai", "id": "Indonesian",
         "ms": "Malay"}


def language(code: object) -> str:
    """Normalise a language code or name to ISO 639-1 where known ("eng" → "en")."""
    value = str(code or "").strip().lower()
    if not value:
        return ""
    value = value.split("-")[0] if value not in ("pt-br",) else value
    if value in LANGUAGES:
        return value
    for short, aliases in LANGUAGES.items():
        if value in aliases:
            return short
    return value


def language_name(code: str) -> str:
    short = language(code)
    return NAMES.get(short, code.upper() if code else "Unknown")


@dataclass(frozen=True)
class SubtitlePrefs:
    auto: bool = True  # load the best online subtitle when the file has none in your languages
    secondary: str = ""  # second language shown above the first ("" = off)
    hearing_impaired: str = "Any"
    forced: bool = True  # with audio in your language, show only forced (signs/foreign) lines

    @classmethod
    def load(cls, stored: object) -> SubtitlePrefs:
        data = stored if isinstance(stored, dict) else {}
        secondary = data.get("secondary")
        hi = data.get("hearing_impaired")
        return cls(data.get("auto", True) is not False,
                   language(secondary) if isinstance(secondary, str) else "",
                   hi if hi in HI_MODES else "Any", data.get("forced", True) is not False)

    def dump(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ExternalSubtitle:
    url: str  # http(s) URL or a local path
    lang: str  # ISO 639-1 where known
    source: str  # addon name, or "Local file"
    name: str = ""
    hearing_impaired: bool = False
    forced: bool = False
    local: bool = False

    @property
    def label(self) -> str:
        parts = [language_name(self.lang), self.source]
        if self.hearing_impaired:
            parts.append("SDH")
        if self.forced:
            parts.append("Forced")
        if self.name and self.local:
            parts.append(self.name)
        return " · ".join(parts)


HI = re.compile(r"(?:\b|_)(?:sdh|hi|cc|hearing[ _-]?impaired)(?:\b|_)", re.IGNORECASE)
FORCED = re.compile(r"\bforced\b", re.IGNORECASE)


def parse_addon(source: str, items: Any) -> list[ExternalSubtitle]:
    found = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str):
            continue
        try:
            parts = urlsplit(url)
        except ValueError:
            continue
        if parts.scheme not in ("http", "https") or not parts.hostname:
            continue
        text = " ".join(str(item.get(key) or "") for key in ("id", "name", "title"))
        found.append(ExternalSubtitle(url, language(item.get("lang")), source,
                                      str(item.get("name") or ""), bool(HI.search(text)),
                                      item.get("forced") is True or bool(FORCED.search(text))))
    return list(dict.fromkeys(found))


def local_folders() -> list[Path]:
    home = Path.home()
    downloads = os.environ.get("XDG_DOWNLOAD_DIR") or str(home / "Downloads")
    return [home / "Subtitles", Path(downloads)]


def local_files(folders: list[Path] | None = None, limit: int = 30) -> list[ExternalSubtitle]:
    """Subtitle files in ~/Subtitles and Downloads (top level), newest first."""
    files: list[tuple[float, Path]] = []
    for folder in folders if folders is not None else local_folders():
        try:
            for path in folder.iterdir():
                if path.suffix.lower() in EXTENSIONS and path.is_file():
                    files.append((path.stat().st_mtime, path))
        except OSError:
            continue
    files.sort(reverse=True)
    found = []
    for _, path in files[:limit]:
        # "Movie.2019.en.forced.srt" → language from the last short dotted part.
        tags = path.stem.lower().split(".")[1:]
        lang = next((language(tag) for tag in reversed(tags) if language(tag) in LANGUAGES), "")
        found.append(ExternalSubtitle(str(path), lang, "Local file", path.name,
                                      bool(HI.search(path.stem)), "forced" in tags, local=True))
    return found


def rank(subtitles: list[ExternalSubtitle], languages: list[str], prefs: SubtitlePrefs
         ) -> list[ExternalSubtitle]:
    """Preferred languages in order, then the hearing-impaired preference, then source order."""
    wanted = [language(code) for code in languages if language(code)]

    def key(item: tuple[int, ExternalSubtitle]) -> tuple[int, int, int]:
        index, subtitle = item
        lang = wanted.index(subtitle.lang) if subtitle.lang in wanted else len(wanted)
        hi = 0
        if prefs.hearing_impaired == "Prefer":
            hi = 0 if subtitle.hearing_impaired else 1
        elif prefs.hearing_impaired == "Avoid":
            hi = 1 if subtitle.hearing_impaired else 0
        return lang, hi + (1 if subtitle.forced else 0), index

    return [subtitle for _, subtitle in sorted(enumerate(subtitles), key=key)]


def best(subtitles: list[ExternalSubtitle], languages: list[str], prefs: SubtitlePrefs
         ) -> ExternalSubtitle | None:
    """The best subtitle in one of the preferred languages, else None (never a random one)."""
    wanted = {language(code) for code in languages if language(code)}
    ranked = [item for item in rank(subtitles, languages, prefs) if item.lang in wanted]
    return ranked[0] if ranked else None


class SubtitleCache:
    """Downloads online subtitles once into a size-limited cache folder."""

    def __init__(self, directory: Path, session: requests.Session | None = None) -> None:
        self.directory = directory
        self.session = session or ResourceSession()

    def fetch(self, subtitle: ExternalSubtitle) -> str:
        """Local path for mpv. Raises OSError / requests errors on failure."""
        if subtitle.local:
            return subtitle.url
        suffix = Path(urlsplit(subtitle.url).path).suffix.lower()
        suffix = suffix if suffix in EXTENSIONS else ".srt"
        name = hashlib.sha256(subtitle.url.encode()).hexdigest()[:24] + suffix
        path = self.directory / name
        if path.is_file() and path.stat().st_size:
            os.utime(path)
            return str(path)
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        with NamedTemporaryFile(dir=self.directory, delete=False) as temporary:
            staged = Path(temporary.name)
        try:
            with (self.session.get(subtitle.url, timeout=15, stream=True) as response,
                  staged.open("wb") as output):
                response.raise_for_status()
                size = 0
                for chunk in response.iter_content(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise OSError("The subtitle file is too large.")
                    output.write(chunk)
                if not size:
                    raise OSError("The subtitle file is empty.")
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
        self.trim()
        return str(path)

    def trim(self) -> None:
        try:
            files = sorted((path.stat().st_mtime, path.stat().st_size, path)
                           for path in self.directory.iterdir() if path.suffix in EXTENSIONS and path.is_file())
        except OSError:
            return
        total = sum(size for _, size, _ in files)
        for _, size, path in files:
            if total <= CACHE_LIMIT:
                break
            try:
                path.unlink()
                total -= size
            except OSError:
                pass

    def close(self) -> None:
        self.session.close()
