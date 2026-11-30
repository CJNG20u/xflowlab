"""Local files and Jellyfin, served as a built-in Stremio addon on 127.0.0.1.

Everything downstream (Home rows, Discover, Details, the stream picker, Smart Playback,
subtitles, progress) already speaks the Stremio addon protocol, so local media and Jellyfin
are offered the same way instead of being special-cased across the app:

``http://127.0.0.1:{port}/{secret}/manifest.json`` (``secret`` is random per install, stored
0600 next to the database, so other local users can't browse your files through it).

- **Local files:** video files under the profile's folders (also mounted SMB/NFS shares).
  ``Show.S01E02…`` names become series episodes, other files movies (title and year from the
  name). Files are served with HTTP Range so mpv can seek; same-name ``.srt/.ass/.vtt`` files
  are offered through the ``subtitles`` resource.
- **Jellyfin:** signed in with ``POST /Users/AuthenticateByName``; requests carry the
  ``Authorization: MediaBrowser …, Token="…"`` header. Playback is negotiated with
  ``PlaybackInfo``. The local addon proxies artwork and text subtitles through header auth.
"""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import requests

from .db import Progress
from .jellyfin_playback import (
    DEVICE_PROFILE, PREFIX_JELLYFIN, TICKS_PER_SECOND, SessionInfo, streams, valid_id,
)

from . import local_metadata

log = logging.getLogger(__name__)

SETTING = "local_media"  # {"folders": [...], "jellyfin": {"server","user","user_id","token"}}
PATH = "manifest.json"
PREFIX_LOCAL = "xcllocal:"
VIDEO = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".wmv", ".mpg")
SUBS = (".srt", ".ass", ".ssa", ".vtt")
MAX_FILES = 5000
SCAN_TTL = 60
LOCAL_PAGE = 50
PORTS = range(47231, 47241)
EPISODE = re.compile(r"^(?P<show>.*?)[ ._\-\[]*(?:[Ss](?P<s>\d{1,2})[ ._\-]?[Ee](?P<e>\d{1,3})"
                     r"|(?P<s2>\d{1,2})x(?P<e2>\d{2,3}))")
YEAR = re.compile(r"^(?P<title>.+?)[ ._\-(\[]+(?P<year>(?:19|20)\d\d)(?:[ ._\-)\]]|$)")


def clean(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[._]+", " ", name)).strip(" -[]()")


def key_of(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


@dataclass(frozen=True)
class LocalFile:
    path: str
    title: str
    year: str = ""
    season: int | None = None
    episode: int | None = None

    @property
    def show_key(self) -> str:
        return key_of(self.title.casefold())


def parse_name(path: Path) -> LocalFile:
    stem = path.stem
    match = EPISODE.match(stem)
    if match:
        season = int(match.group("s") or match.group("s2"))
        episode = int(match.group("e") or match.group("e2"))
        show = clean(match.group("show")) or clean(path.parent.name)
        return LocalFile(str(path), show, "", season, episode)
    match = YEAR.match(stem)
    if match:
        return LocalFile(str(path), clean(match.group("title")), match.group("year"))
    return LocalFile(str(path), clean(stem))


def scan(folders: list[str], limit: int = MAX_FILES) -> list[LocalFile]:
    found: list[LocalFile] = []
    for folder in folders:
        for root, dirs, files in os.walk(folder, followlinks=False):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in sorted(files):
                if name.lower().endswith(VIDEO) and not name.startswith("."):
                    found.append(parse_name(Path(root) / name))
                    if len(found) >= limit:
                        return found
    return found


def jellyfin_header(device_id: str, version: str, token: str = "") -> str:
    parts = ['Client="xCinemaLab"', 'Device="HTPC"', f'DeviceId="{device_id}"',
             f'Version="{version}"']
    if token:
        parts.append(f'Token="{token}"')
    return "MediaBrowser " + ", ".join(parts)


class JellyfinError(Exception):
    pass


def jellyfin_sign_in(session: requests.Session, server: str, user: str, password: str,
                     device_id: str, version: str) -> dict[str, str]:
    """Trade a username and password for a token. The password is never stored."""
    server = server.rstrip("/")
    try:
        address = urlsplit(server)
        if (address.scheme not in ("http", "https") or not address.hostname or address.username
                or address.password or address.query or address.fragment):
            raise ValueError()
        _ = address.port
    except ValueError:
        raise JellyfinError("Enter a Jellyfin server address without credentials or a query.") from None
    try:
        response = session.post(f"{server}/Users/AuthenticateByName", timeout=10, json={
            "Username": user, "Pw": password},
            headers={"Authorization": jellyfin_header(device_id, version)}, allow_redirects=False)
    except requests.RequestException:
        raise JellyfinError("Couldn't reach the Jellyfin server.") from None
    if response.status_code in (401, 403):
        raise JellyfinError("Jellyfin didn't accept that username or password.")
    if not 200 <= response.status_code < 300:
        raise JellyfinError(f"Jellyfin answered HTTP {response.status_code}.")
    try:
        data = response.json()
        if not data["AccessToken"] or not data["User"]["Id"]:
            raise ValueError()
        return {"server": server, "user": user, "user_id": str(data["User"]["Id"]),
                "token": str(data["AccessToken"])}
    except (KeyError, TypeError, ValueError):
        raise JellyfinError("Jellyfin sent an unexpected answer.") from None


def jf_resume_data(item: dict[str, Any]) -> dict[str, Any]:
    data = item.get("UserData")
    if not isinstance(data, dict):
        return {}
    return {"position": data.get("PlaybackPositionTicks"), "duration": item.get("RunTimeTicks"),
            "watched": data.get("Played"), "updated": data.get("LastPlayedDate")}


def jellyfin_progress(meta: dict[str, Any]) -> list[Progress]:
    item_id = meta.get("id")
    if not isinstance(item_id, str) or not item_id.startswith(PREFIX_JELLYFIN):
        return []
    items = meta.get("videos") if meta.get("type") == "series" else [meta]
    result = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or not isinstance(data := item.get("jellyfinProgress"), dict):
            continue
        position, duration = data.get("position"), data.get("duration")
        position = position / TICKS_PER_SECOND if type(position) is int and position > 0 else 0
        duration = duration / TICKS_PER_SECOND if type(duration) is int and duration > 0 else 0
        updated = data.get("updated")
        if (position or data.get("watched") is True) and isinstance(updated, str):
            result.append(Progress(meta["type"], item_id, item.get("id", "") if item is not meta
                                   else "", position, duration, data.get("watched") is True, updated))
    return result


@dataclass
class Config:
    folders: list[str] = field(default_factory=list)
    jellyfin: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, stored: object) -> Config:
        data = stored if isinstance(stored, dict) else {}
        folders = [str(item) for item in data.get("folders") or [] if isinstance(item, str)]
        jellyfin = data.get("jellyfin")
        jellyfin = {key: str(jellyfin.get(key) or "") for key in
                    ("server", "user", "user_id", "token")} if isinstance(jellyfin, dict) and all(
                        jellyfin.get(key) for key in ("server", "user_id", "token")) else {}
        return cls(folders[:20], jellyfin)

    def dump(self) -> dict[str, Any]:
        return {"folders": self.folders, "jellyfin": self.jellyfin}

    @property
    def active(self) -> bool:
        return bool(self.folders or self.jellyfin)


def manifest(config: Config) -> dict[str, Any]:
    catalogs = []
    if config.folders:
        catalogs += [{"type": "movie", "id": "local-movies", "name": "Local movies",
                      "extra": [{"name": "skip"}]},
                     {"type": "series", "id": "local-series", "name": "Local series",
                      "extra": [{"name": "skip"}]}]
    if config.jellyfin:
        catalogs += [{"type": "movie", "id": "jf-movies", "name": "Jellyfin movies",
                      "extra": [{"name": "skip"}]},
                     {"type": "series", "id": "jf-series", "name": "Jellyfin series",
                      "extra": [{"name": "skip"}]}]
    return {"id": "io.github.cjng20u.xcinemalab.local", "version": "1.0.0",
            "name": "Local & Jellyfin", "types": ["movie", "series"],
            "idPrefixes": [PREFIX_LOCAL, PREFIX_JELLYFIN],
            "resources": ["catalog", "meta", "stream", "subtitles"], "catalogs": catalogs,
            "description": "Your own files and Jellyfin server"}


class LocalSource:
    """The built-in addon server. ``config()`` returns the active profile's settings."""

    def __init__(self, config: Callable[[], Config], secret: str, version: str,
                 device_id: str, session: requests.Session | None = None) -> None:
        self.config = config
        self.secret = secret
        self.version = version
        self.device_id = device_id
        self.session = session or requests.Session()
        self.lock = threading.Lock()
        self.files: list[LocalFile] = []
        self.artwork_paths: OrderedDict[str, str] = OrderedDict()
        self.scan_lock = threading.Lock()
        self.scanned: tuple[tuple[str, ...], float] = ((), 0.0)
        self.server: ThreadingHTTPServer | None = None
        for port in [*PORTS, 0]:
            try:
                self.server = ThreadingHTTPServer(("127.0.0.1", port), self.handler())
                break
            except OSError:
                continue
        if self.server is None:
            raise OSError("No free port for the local media addon")
        self.reports = ThreadPoolExecutor(max_workers=1, thread_name_prefix="jellyfin-report")
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True,
                         name="local-source").start()

    @property
    def url(self) -> str:
        assert self.server is not None
        return f"http://127.0.0.1:{self.server.server_address[1]}/{self.secret}/{PATH}"

    def base(self) -> str:
        return self.url.removesuffix("/" + PATH)

    def close(self) -> None:
        if self.server is not None:
            self.server.shutdown()
            self.server.server_close()
        self.reports.shutdown(wait=True, cancel_futures=False)
        self.session.close()

    # -- local files ----------------------------------------------------- #

    def local_files(self) -> list[LocalFile]:
        folders = tuple(self.config().folders)
        with self.scan_lock:
            if self.scanned[0] == folders and time.monotonic() - self.scanned[1] < SCAN_TTL:
                return self.files
            self.files = scan(list(folders))
            self.scanned = folders, time.monotonic()
            return self.files

    def artwork_url(self, path: Path) -> str:
        key = key_of(str(path))
        with self.lock:
            self.artwork_paths[key] = str(path)
            self.artwork_paths.move_to_end(key)
            if len(self.artwork_paths) > 2000:
                self.artwork_paths.popitem(last=False)
        return f"{self.base()}/artwork/{key}"

    def local_art(self, item: LocalFile, type_: str) -> dict[str, Any]:
        video = Path(item.path)
        if not self.allowed(item.path):
            return {}
        if type_ == "movie":
            directory = video.parent
            own_folder = clean(directory.name).casefold().startswith(item.title.casefold())
            nfos = [video.with_suffix(".nfo"), *([directory / "movie.nfo"] if own_folder else [])]
            meta = local_metadata.read_nfo(nfos, "movie", self.allowed)
            art = local_metadata.artwork(directory, video.stem, own_folder, self.allowed)
        else:
            directory = local_metadata.series_directory(video)
            meta = local_metadata.read_nfo([directory / "tvshow.nfo"], "tvshow", self.allowed)
            own_folder = clean(directory.name).casefold().startswith(item.title.casefold())
            art = local_metadata.artwork(directory, "", own_folder, self.allowed)
        return {**meta, **{name: self.artwork_url(path) for name, path in art.items()}}

    def allowed(self, path: str) -> bool:
        real = os.path.realpath(path)
        return any(real == os.path.realpath(folder) or real.startswith(
            os.path.realpath(folder) + os.sep) for folder in self.config().folders)

    def local_catalog(self, type_: str, skip: int = 0) -> list[dict[str, Any]]:
        files = self.local_files()
        if type_ == "movie":
            movies = [item for item in files if item.season is None]
            return [{"id": f"{PREFIX_LOCAL}m:{key_of(item.path)}", "type": "movie",
                     "name": item.title, "releaseInfo": item.year, **self.local_art(item, type_)}
                    for item in movies[skip:skip + LOCAL_PAGE]]
        shows: dict[str, LocalFile] = {}
        for item in files:
            if item.season is not None:
                shows.setdefault(item.show_key, item)
        return [{"id": f"{PREFIX_LOCAL}s:{key}", "type": "series", "name": item.title,
                 **self.local_art(item, type_)}
                for key, item in list(shows.items())[skip:skip + LOCAL_PAGE]]

    def local_meta(self, type_: str, item_id: str) -> dict[str, Any] | None:
        files = self.local_files()
        kind, _, key = item_id.removeprefix(PREFIX_LOCAL).partition(":")
        if kind == "m":
            item = next((item for item in files if key_of(item.path) == key), None)
            return None if item is None else {
                "id": item_id, "type": "movie", "name": item.title, "releaseInfo": item.year,
                "description": Path(item.path).name, **self.local_art(item, "movie")}
        episodes = sorted((item for item in files if item.season is not None
                           and item.show_key == key), key=lambda item: (item.season, item.episode))
        if not episodes:
            return None
        videos = []
        for item in episodes:
            video = Path(item.path)
            extras = local_metadata.read_nfo([video.with_suffix(".nfo")], "episodedetails",
                                             self.allowed)
            videos.append({"id": f"{item_id}:{item.season}:{item.episode}", "season": item.season,
                           "episode": item.episode, "title": extras.get("name", video.stem),
                           "overview": extras.get("description", ""), "released": extras.get("released", "")})
        return {"id": item_id, "type": "series", "name": episodes[0].title, "videos": videos,
                **self.local_art(episodes[0], "series")}

    def local_file(self, item_id: str) -> LocalFile | None:
        files = self.local_files()
        rest = item_id.removeprefix(PREFIX_LOCAL)
        if rest.startswith("m:"):
            return next((item for item in files if key_of(item.path) == rest[2:]), None)
        parts = rest.split(":")
        if len(parts) == 4 and parts[0] == "s" and parts[2].isdigit() and parts[3].isdigit():
            return next((item for item in files if item.show_key == parts[1]
                         and item.season == int(parts[2])
                         and item.episode == int(parts[3])), None)
        return None

    def local_streams(self, item_id: str) -> list[dict[str, Any]]:
        item = self.local_file(item_id)
        if item is None:
            return []
        size = os.path.getsize(item.path) if os.path.exists(item.path) else 0
        return [{"name": "Local file", "title": Path(item.path).name,
                 "url": f"{self.base()}/file/{key_of(item.path)}",
                 "behaviorHints": {"videoSize": size, "notWebReady": True}}]

    def local_subtitles(self, item_id: str) -> list[dict[str, Any]]:
        item = self.local_file(item_id)
        if item is None:
            return []
        video = Path(item.path)
        found = []
        for path in sorted(video.parent.glob(glob_escape(video.stem) + "*")):
            if path.suffix.lower() in SUBS:
                tags = path.stem[len(video.stem):].strip(".").split(".")
                lang = next((tag for tag in reversed(tags) if 2 <= len(tag) <= 3
                             and tag.isalpha()), "")
                found.append({"id": path.name, "lang": lang,
                              "url": f"{self.base()}/subfile/{key_of(str(path))}"})
        return found

    def path_for(self, key: str, subtitles: bool = False) -> str | None:
        for item in self.local_files():
            if not subtitles and key_of(item.path) == key:
                return item.path
            if subtitles:
                for path in Path(item.path).parent.iterdir():
                    if path.suffix.lower() in SUBS and key_of(str(path)) == key:
                        return str(path)
        return None

    # -- Jellyfin ---------------------------------------------------------- #

    def jf(self, path: str, params: dict[str, Any] | None = None, *,
           account: dict[str, str] | None = None) -> Any:
        config = self.config().jellyfin if account is None else account
        if not config:
            return None
        try:
            response = self.session.get(f"{config['server']}{path}", params=params, timeout=10,
                                        headers={"Authorization": self.jf_auth(config)},
                                        allow_redirects=False)
        except requests.RequestException:
            raise JellyfinError("Couldn't reach the Jellyfin server.") from None
        if response.status_code in (401, 403):
            raise JellyfinError("Jellyfin sign-in expired. Sign in again in Settings.")
        if not 200 <= response.status_code < 300:
            raise JellyfinError(f"Jellyfin answered HTTP {response.status_code}.")
        try:
            return response.json()
        except ValueError:
            raise JellyfinError("Jellyfin sent an unexpected answer.") from None

    def jellyfin_item(self, type_: str, video_id: str,
                      account: dict[str, str] | None = None) -> str:
        """The Jellyfin item id behind a movie or episode id ("" when it can't be found)."""
        raw = video_id.removeprefix(PREFIX_JELLYFIN)
        if type_ != "series":
            return raw
        series = raw.partition(":")[0]
        meta = self.jf_meta_full("series", PREFIX_JELLYFIN + series, account=account) or {}
        return next((str(video.get("jellyfin_id")) for video in meta.get("videos") or []
                     if video["id"] == video_id), "")

    def report(self, event: str, type_: str, video_id: str, position_s: float,
               item_id: str = "", *, session: SessionInfo | None = None,
               account: dict[str, str] | None = None) -> str:
        """Tell Jellyfin playback started, paused or stopped (blocking; call on a worker).

        Jellyfin keeps resume points and marks an item played on Stopped near the end, so its
        own apps continue where xCinemaLab stopped. Returns the resolved item id for reuse."""
        config = self.config().jellyfin if account is None else account
        if not config or not video_id.startswith(PREFIX_JELLYFIN):
            return ""
        item_id = session.item if session else item_id or self.jellyfin_item(type_, video_id, config)
        if not item_id:
            return ""
        path = {"start": "/Sessions/Playing", "pause": "/Sessions/Playing/Progress",
                "progress": "/Sessions/Playing/Progress", "resume": "/Sessions/Playing/Progress",
                "stop": "/Sessions/Playing/Stopped"}.get(event)
        if path is None:
            return item_id
        body: dict[str, Any] = {"ItemId": item_id,
                                "PositionTicks": int(max(position_s, 0) * TICKS_PER_SECOND)}
        if event != "stop":
            body.update(PlayMethod=session.method if session else "DirectPlay",
                        CanSeek=True, IsPaused=event == "pause")
        if session is not None:
            body.update(MediaSourceId=session.source, PlaySessionId=session.session)
        try:
            response = self.session.post(f"{config['server']}{path}", json=body, timeout=10,
                                         headers={"Authorization": self.jf_auth(config)},
                                         allow_redirects=False)
            if not response.ok:
                log.info("Jellyfin playback report answered HTTP %s", response.status_code)
        except requests.RequestException as error:
            log.info("Jellyfin playback report failed (%s)", type(error).__name__)
        return item_id

    def report_ordered(self, event: str, type_: str, video_id: str, position: float,
                       account: dict[str, str], session: SessionInfo | None) -> None:
        def report() -> None:
            try:
                self.report(event, type_, video_id, position, session=session, account=account)
            except JellyfinError as error:
                log.info("Jellyfin playback report: %s", error)

        self.reports.submit(report)

    def jf_auth(self, account: dict[str, str] | None = None) -> str:
        config = self.config().jellyfin if account is None else account
        return jellyfin_header(self.device_id, self.version, config["token"])

    def jf_meta(self, item: dict[str, Any], type_: str,
                account: dict[str, str]) -> dict[str, Any]:
        item_id = str(item.get("Id"))
        base = f"{self.base()}/jf-image/{self.account_key(account)}/{quote(item_id, safe='')}"
        meta = {"id": PREFIX_JELLYFIN + item_id, "type": type_, "name": item.get("Name") or "",
                "description": item.get("Overview") or "",
                "releaseInfo": str(item.get("ProductionYear") or ""),
                "poster": f"{base}/primary", "background": f"{base}/backdrop"}
        rating = item.get("OfficialRating")
        if rating:
            meta["certification"] = rating
        imdb = (item.get("ProviderIds") or {}).get("Imdb")
        if imdb:
            meta["imdb_id"] = imdb
        if type_ == "movie":
            meta["jellyfinProgress"] = jf_resume_data(item)
        return meta

    def jf_catalog(self, type_: str, skip: int) -> list[dict[str, Any]]:
        config = self.config().jellyfin
        user = config["user_id"]
        data = self.jf(f"/Users/{quote(user)}/Items", {
            "IncludeItemTypes": "Movie" if type_ == "movie" else "Series", "Recursive": "true",
            "SortBy": "DateCreated", "SortOrder": "Descending", "StartIndex": skip,
            "Limit": 50, "Fields": "Overview,ProductionYear,ProviderIds,OfficialRating"},
            account=config)
        return [self.jf_meta(item, type_, config) for item in (data or {}).get("Items") or []
                if isinstance(item, dict) and item.get("Id")]

    def jf_meta_full(self, type_: str, item_id: str, *,
                     account: dict[str, str] | None = None) -> dict[str, Any] | None:
        config = self.config().jellyfin if account is None else account
        if not config:
            return None
        user = config["user_id"]
        raw = item_id.removeprefix(PREFIX_JELLYFIN)
        if not valid_id(raw):
            return None
        item = self.jf(f"/Users/{quote(user)}/Items/{quote(raw)}", account=config)
        if not isinstance(item, dict):
            return None
        meta = self.jf_meta(item, type_, config)
        if type_ == "series":
            episodes = self.jf(f"/Shows/{quote(raw)}/Episodes",
                               {"UserId": user, "Fields": "Overview"}, account=config)
            meta["videos"] = [
                {"id": f"{item_id}:{ep.get('ParentIndexNumber')}:{ep.get('IndexNumber')}",
                 "season": ep.get("ParentIndexNumber"), "episode": ep.get("IndexNumber"),
                 "title": ep.get("Name") or "", "overview": ep.get("Overview") or "",
                 "jellyfin_id": ep.get("Id"), "jellyfinProgress": jf_resume_data(ep)}
                for ep in (episodes or {}).get("Items") or []
                if isinstance(ep, dict) and isinstance(ep.get("ParentIndexNumber"), int)
                and isinstance(ep.get("IndexNumber"), int)]
        return meta

    @staticmethod
    def account_key(account: dict[str, str]) -> str:
        return key_of(account["server"] + ":" + account["user_id"])

    def jf_subtitles(self, type_: str, video_id: str) -> list[dict[str, Any]]:
        account = self.config().jellyfin
        if not account:
            return []
        item = self.jellyfin_item(type_, video_id, account)
        if not valid_id(item):
            return []
        media = self.jf(f"/Users/{quote(account['user_id'])}/Items/{item}",
                        {"Fields": "MediaSources"}, account=account)
        if not isinstance(media, dict):
            return []
        offerings = []
        for source in media.get("MediaSources") or []:
            if not isinstance(source, dict) or not valid_id(source.get("Id")):
                continue
            for track in source.get("MediaStreams") or []:
                if not isinstance(track, dict) or track.get("Type") != "Subtitle":
                    continue
                index, codec = track.get("Index"), track.get("Codec")
                if type(index) is not int or index < 0 or codec not in ("srt", "subrip", "ssa",
                                                                      "ass", "webvtt"):
                    continue
                fmt = {"subrip": "srt", "webvtt": "vtt"}.get(codec, codec)
                suffix = f"{self.account_key(account)}/{item}/{source['Id']}/{index}.{fmt}"
                offerings.append({"id": suffix, "url": f"{self.base()}/jf-sub/{suffix}",
                                  "lang": track.get("Language") or "",
                                  "name": track.get("DisplayTitle") or "",
                                  "forced": track.get("IsForced") is True})
        return offerings[:64]

    def jf_binary(self, path: str, account: dict[str, str], limit: int
                  ) -> tuple[bytes, str] | None:
        try:
            with self.session.get(f"{account['server']}{path}", timeout=7, stream=True,
                                  headers={"Authorization": self.jf_auth(account)},
                                  allow_redirects=False) as response:
                if response.status_code != 200:
                    return None
                data = bytearray()
                for block in response.iter_content(65536):
                    data.extend(block)
                    if len(data) > limit:
                        return None
                return bytes(data), response.headers.get("Content-Type", "")
        except requests.RequestException:
            return None

    def jf_playback_info(self, account: dict[str, str], item_id: str, *,
                         compatibility: bool = False) -> dict[str, Any] | None:
        direct = not compatibility
        try:
            response = self.session.post(f"{account['server']}/Items/{item_id}/PlaybackInfo",
                                         timeout=7, allow_redirects=False,
                                         headers={"Authorization": self.jf_auth(account)},
                                         json={"UserId": account["user_id"],
                                               "DeviceProfile": DEVICE_PROFILE,
                                               "EnableDirectPlay": direct,
                                               "EnableDirectStream": direct,
                                               "EnableTranscoding": True,
                                               "AllowVideoStreamCopy": direct,
                                               "AllowAudioStreamCopy": direct})
        except requests.RequestException:
            raise JellyfinError("Couldn't negotiate playback with Jellyfin.") from None
        if response.status_code in (404, 405, 501):
            return None  # Older servers can still use the static stream endpoint.
        if response.status_code in (401, 403):
            raise JellyfinError("Jellyfin sign-in expired or playback is restricted.")
        if response.status_code != 200:
            raise JellyfinError(f"Jellyfin playback info returned HTTP {response.status_code}.")
        try:
            result = response.json()
        except ValueError:
            raise JellyfinError("Jellyfin sent invalid playback info.") from None
        if not isinstance(result, dict) or not isinstance(result.get("MediaSources"), list):
            raise JellyfinError("Jellyfin sent invalid playback info.")
        return result

    def jf_streams(self, type_: str, item_id: str) -> list[dict[str, Any]]:
        account = self.config().jellyfin.copy()
        if not account:
            return []
        target = self.jellyfin_item(type_, item_id, account)
        if not valid_id(target):
            return []
        server, auth = account["server"], self.jf_auth(account)
        info = self.jf_playback_info(account, target)
        if info is None:
            return [{"name": "Jellyfin", "title": "Direct play",
                     "url": f"{server}/Videos/{quote(target)}/stream?static=true",
                     "behaviorHints": {"notWebReady": True, "proxyHeaders": {
                         "request": {"Authorization": auth}}}}]
        chosen = streams(info, server, target, auth)
        can_transcode = any(isinstance(entry, dict) and entry.get("SupportsTranscoding") is True
                            for entry in info["MediaSources"])
        if can_transcode and chosen and all(
                item["behaviorHints"]["xcinemaJellyfin"]["method"] != "Transcode" for item in chosen):
            try:
                alternative = self.jf_playback_info(account, target, compatibility=True)
                if alternative is not None:
                    chosen.extend(streams(alternative, server, target, auth, compatibility=True))
            except JellyfinError as error:
                log.info("Jellyfin compatible playback: %s", error)
        return chosen

    # -- HTTP ------------------------------------------------------------------ #

    def answer(self, resource: str, type_: str, item_id: str, extra: str) -> Any:
        config = self.config()
        local, jellyfin = item_id.startswith(PREFIX_LOCAL), item_id.startswith(PREFIX_JELLYFIN)
        if resource == "catalog":
            skip = 0
            match = re.search(r"skip=(\d+)", extra)
            if match:
                skip = int(match.group(1))
            if item_id.startswith("local-") and config.folders:
                return {"metas": self.local_catalog(type_, skip)}
            if item_id.startswith("jf-") and config.jellyfin:
                return {"metas": self.jf_catalog(type_, skip)}
            return {"metas": []}
        if resource == "meta":
            meta = (self.local_meta(type_, item_id) if local else
                    self.jf_meta_full(type_, item_id) if jellyfin and config.jellyfin else None)
            return {"meta": meta}
        if resource == "stream":
            return {"streams": self.local_streams(item_id) if local else
                    self.jf_streams(type_, item_id) if jellyfin and config.jellyfin else []}
        if resource == "subtitles":
            return {"subtitles": self.local_subtitles(item_id) if local else
                    self.jf_subtitles(type_, item_id) if jellyfin else []}
        return None

    def handler(self) -> type[BaseHTTPRequestHandler]:
        source = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return

            def json(self, status: int, data: Any) -> None:
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                parts = [unquote(part) for part in urlsplit(self.path).path.split("/") if part]
                if not parts or not secrets.compare_digest(parts[0], source.secret):
                    self.json(404, {"error": "not found"})
                    return
                parts = parts[1:]
                try:
                    if parts == [PATH]:
                        self.json(200, manifest(source.config()))
                    elif len(parts) == 2 and parts[0] in ("file", "subfile", "artwork"):
                        self.send_file(parts[0], parts[1])
                    elif parts and parts[0] in ("jf-sub", "jf-image"):
                        self.send_jellyfin(parts)
                    elif len(parts) >= 3 and parts[-1].endswith(".json"):
                        extra = parts[3].removesuffix(".json") if len(parts) == 4 else ""
                        item = parts[2].removesuffix(".json")
                        data = source.answer(parts[0], parts[1], item, extra)
                        self.json(200 if data is not None else 404, data or {})
                    else:
                        self.json(404, {"error": "not found"})
                except JellyfinError as error:
                    self.json(502, {"error": str(error)})
                except (OSError, ValueError):
                    log.exception("Local media request failed")
                    self.json(500, {"error": "failed"})

            def send_jellyfin(self, parts: list[str]) -> None:
                account = source.config().jellyfin
                if (len(parts) < 4 or not account or parts[1] != source.account_key(account)
                        or not valid_id(parts[2])):
                    self.json(404, {"error": "not found"})
                    return
                result = None
                if parts[0] == "jf-image" and len(parts) == 4 and parts[3] in ("primary", "backdrop"):
                    image = parts[3].capitalize()
                    bounds = "maxHeight=600" if image == "Primary" else "maxWidth=1920"
                    result = source.jf_binary(f"/Items/{parts[2]}/Images/{image}?{bounds}",
                                              account, 8 * 1024 * 1024)
                    if result is not None and not result[1].startswith("image/"):
                        result = None
                elif parts[0] == "jf-sub" and len(parts) == 5 and valid_id(parts[3]):
                    index, _, fmt = parts[4].partition(".")
                    if (len(index) <= 5 and index.isascii() and index.isdigit()
                            and fmt in ("srt", "ass", "ssa", "vtt")):
                        result = source.jf_binary(
                            f"/Videos/{parts[2]}/{parts[3]}/Subtitles/{index}/Stream.{fmt}",
                            account, 2 * 1024 * 1024,
                        )
                        if result is not None:
                            result = result[0], "text/plain; charset=utf-8"
                if result is None:
                    self.json(404, {"error": "not found"})
                    return
                data, content_type = result
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def send_file(self, resource: str, key: str) -> None:
                if resource == "artwork":
                    with source.lock:
                        path = source.artwork_paths.get(key)
                else:
                    path = source.path_for(key, resource == "subfile")
                if path is None or not source.allowed(path):
                    self.json(404, {"error": "not found"})
                    return
                size = os.path.getsize(path)
                start, end = 0, size - 1
                match = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
                status = 200
                if match and (match.group(1) or match.group(2)):
                    if match.group(1):
                        start = int(match.group(1))
                        end = int(match.group(2)) if match.group(2) else size - 1
                    else:
                        start = max(0, size - int(match.group(2)))
                    end = min(end, size - 1)
                    if start > end:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.end_headers()
                        return
                    status = 206
                self.send_response(status)
                self.send_header("Accept-Ranges", "bytes")
                if resource == "artwork":
                    self.send_header("Content-Type", mimetypes.guess_type(path)[0]
                                     or "application/octet-stream")
                self.send_header("Content-Length", str(end - start + 1))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                with open(path, "rb") as handle:
                    handle.seek(start)
                    remaining = end - start + 1
                    while remaining > 0:
                        chunk = handle.read(min(1 << 20, remaining))
                        if not chunk:
                            break
                        try:
                            self.wfile.write(chunk)
                        except (BrokenPipeError, ConnectionResetError):
                            return  # mpv seeked or stopped
                        remaining -= len(chunk)

        return Handler


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)


def identity(path: Path) -> tuple[str, str]:
    """(secret, device id) for this install, created once and kept 0600."""
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict) and data.get("secret") and data.get("device"):
            return str(data["secret"]), str(data["device"])
    except (OSError, ValueError):
        pass
    data = {"secret": secrets.token_urlsafe(18), "device": str(uuid.uuid4())}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        path.chmod(0o600)
    except OSError:
        log.warning("Could not save the local addon identity")
    return data["secret"], data["device"]
