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
  ``Authorization: MediaBrowser …, Token="…"`` header. Streams are direct play
  (``/Videos/{id}/stream?static=true``) with that header passed to mpv as a request header, so
  the token never appears in a URL.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit

import requests

log = logging.getLogger(__name__)

SETTING = "local_media"  # {"folders": [...], "jellyfin": {"server","user","user_id","token"}}
PATH = "manifest.json"
PREFIX_LOCAL = "xcllocal:"
PREFIX_JELLYFIN = "xcljf:"
TICKS_PER_SECOND = 10_000_000  # Jellyfin positions are .NET ticks (100 ns)
VIDEO = (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".webm", ".ts", ".m2ts", ".wmv", ".mpg")
SUBS = (".srt", ".ass", ".ssa", ".vtt")
MAX_FILES = 5000
SCAN_TTL = 60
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
        response = session.post(f"{server}/Users/AuthenticateByName", timeout=10, json={
            "Username": user, "Pw": password},
            headers={"Authorization": jellyfin_header(device_id, version)})
    except requests.RequestException:
        raise JellyfinError("Couldn't reach the Jellyfin server.") from None
    if response.status_code in (401, 403):
        raise JellyfinError("Jellyfin didn't accept that username or password.")
    if not response.ok:
        raise JellyfinError(f"Jellyfin answered HTTP {response.status_code}.")
    data = response.json()
    try:
        return {"server": server, "user": user, "user_id": str(data["User"]["Id"]),
                "token": str(data["AccessToken"])}
    except (KeyError, TypeError):
        raise JellyfinError("Jellyfin sent an unexpected answer.") from None


@dataclass
class Config:
    folders: list[str] = field(default_factory=list)
    jellyfin: dict[str, str] = field(default_factory=dict)

    @classmethod
    def load(cls, stored: object) -> Config:
        data = stored if isinstance(stored, dict) else {}
        folders = [str(item) for item in data.get("folders") or [] if isinstance(item, str)]
        jellyfin = data.get("jellyfin")
        jellyfin = {key: str(value) for key, value in jellyfin.items()} \
            if isinstance(jellyfin, dict) and {"server", "user_id", "token"} <= set(jellyfin) \
            else {}
        return cls(folders[:20], jellyfin)

    def dump(self) -> dict[str, Any]:
        return {"folders": self.folders, "jellyfin": self.jellyfin}

    @property
    def active(self) -> bool:
        return bool(self.folders or self.jellyfin)


def manifest(config: Config) -> dict[str, Any]:
    catalogs = []
    if config.folders:
        catalogs += [{"type": "movie", "id": "local-movies", "name": "Local movies"},
                     {"type": "series", "id": "local-series", "name": "Local series"}]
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
        self.session.close()

    # -- local files ----------------------------------------------------- #

    def local_files(self) -> list[LocalFile]:
        folders = tuple(self.config().folders)
        with self.lock:
            if self.scanned[0] == folders and time.monotonic() - self.scanned[1] < SCAN_TTL:
                return self.files
        files = scan(list(folders))
        with self.lock:
            self.files, self.scanned = files, (folders, time.monotonic())
        return files

    def allowed(self, path: str) -> bool:
        real = os.path.realpath(path)
        return any(real == os.path.realpath(folder) or real.startswith(
            os.path.realpath(folder) + os.sep) for folder in self.config().folders)

    def local_catalog(self, type_: str) -> list[dict[str, Any]]:
        files = self.local_files()
        if type_ == "movie":
            return [{"id": f"{PREFIX_LOCAL}m:{key_of(item.path)}", "type": "movie",
                     "name": item.title, "releaseInfo": item.year}
                    for item in files if item.season is None]
        shows: dict[str, LocalFile] = {}
        for item in files:
            if item.season is not None:
                shows.setdefault(item.show_key, item)
        return [{"id": f"{PREFIX_LOCAL}s:{key}", "type": "series", "name": item.title}
                for key, item in shows.items()]

    def local_meta(self, type_: str, item_id: str) -> dict[str, Any] | None:
        files = self.local_files()
        kind, _, key = item_id.removeprefix(PREFIX_LOCAL).partition(":")
        if kind == "m":
            item = next((item for item in files if key_of(item.path) == key), None)
            return None if item is None else {
                "id": item_id, "type": "movie", "name": item.title, "releaseInfo": item.year,
                "description": Path(item.path).name}
        episodes = sorted((item for item in files if item.season is not None
                           and item.show_key == key), key=lambda item: (item.season, item.episode))
        if not episodes:
            return None
        return {"id": item_id, "type": "series", "name": episodes[0].title, "videos": [
            {"id": f"{item_id}:{item.season}:{item.episode}", "season": item.season,
             "episode": item.episode, "title": Path(item.path).stem} for item in episodes]}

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

    def jf(self, path: str, params: dict[str, Any] | None = None) -> Any:
        config = self.config().jellyfin
        if not config:
            return None
        try:
            response = self.session.get(f"{config['server']}{path}", params=params, timeout=10,
                                        headers={"Authorization": self.jf_auth()})
        except requests.RequestException:
            raise JellyfinError("Couldn't reach the Jellyfin server.") from None
        if response.status_code == 401:
            raise JellyfinError("Jellyfin sign-in expired. Sign in again in Settings.")
        if not response.ok:
            raise JellyfinError(f"Jellyfin answered HTTP {response.status_code}.")
        return response.json()

    def jellyfin_item(self, type_: str, video_id: str) -> str:
        """The Jellyfin item id behind a movie or episode id ("" when it can't be found)."""
        raw = video_id.removeprefix(PREFIX_JELLYFIN)
        if type_ != "series":
            return raw
        series = raw.partition(":")[0]
        meta = self.jf_meta_full("series", PREFIX_JELLYFIN + series) or {}
        return next((str(video.get("jellyfin_id")) for video in meta.get("videos") or []
                     if video["id"] == video_id), "")

    def report(self, event: str, type_: str, video_id: str, position_s: float,
               item_id: str = "") -> str:
        """Tell Jellyfin playback started, paused or stopped (blocking; call on a worker).

        Jellyfin keeps resume points and marks an item played on Stopped near the end, so its
        own apps continue where xCinemaLab stopped. Returns the resolved item id for reuse."""
        config = self.config().jellyfin
        if not config or not video_id.startswith(PREFIX_JELLYFIN):
            return ""
        item_id = item_id or self.jellyfin_item(type_, video_id)
        if not item_id:
            return ""
        path = {"start": "/Sessions/Playing", "pause": "/Sessions/Playing/Progress",
                "stop": "/Sessions/Playing/Stopped"}.get(event)
        if path is None:
            return item_id
        body: dict[str, Any] = {"ItemId": item_id,
                                "PositionTicks": int(max(position_s, 0) * TICKS_PER_SECOND)}
        if event != "stop":
            body.update(PlayMethod="DirectPlay", CanSeek=True, IsPaused=event == "pause")
        try:
            response = self.session.post(f"{config['server']}{path}", json=body, timeout=10,
                                         headers={"Authorization": self.jf_auth()})
            if not response.ok:
                log.info("Jellyfin playback report answered HTTP %s", response.status_code)
        except requests.RequestException as error:
            log.info("Jellyfin playback report failed (%s)", type(error).__name__)
        return item_id

    def jf_auth(self) -> str:
        return jellyfin_header(self.device_id, self.version, self.config().jellyfin["token"])

    def jf_meta(self, item: dict[str, Any], type_: str) -> dict[str, Any]:
        server = self.config().jellyfin["server"]
        item_id = str(item.get("Id"))
        meta = {"id": PREFIX_JELLYFIN + item_id, "type": type_, "name": item.get("Name") or "",
                "description": item.get("Overview") or "",
                "releaseInfo": str(item.get("ProductionYear") or ""),
                "poster": f"{server}/Items/{quote(item_id)}/Images/Primary?maxHeight=600",
                "background": f"{server}/Items/{quote(item_id)}/Images/Backdrop?maxWidth=1920"}
        rating = item.get("OfficialRating")
        if rating:
            meta["certification"] = rating
        imdb = (item.get("ProviderIds") or {}).get("Imdb")
        if imdb:
            meta["imdb_id"] = imdb
        return meta

    def jf_catalog(self, type_: str, skip: int) -> list[dict[str, Any]]:
        user = self.config().jellyfin["user_id"]
        data = self.jf(f"/Users/{quote(user)}/Items", {
            "IncludeItemTypes": "Movie" if type_ == "movie" else "Series", "Recursive": "true",
            "SortBy": "DateCreated", "SortOrder": "Descending", "StartIndex": skip,
            "Limit": 50, "Fields": "Overview,ProductionYear,ProviderIds,OfficialRating"})
        return [self.jf_meta(item, type_) for item in (data or {}).get("Items") or []
                if isinstance(item, dict) and item.get("Id")]

    def jf_meta_full(self, type_: str, item_id: str) -> dict[str, Any] | None:
        user = self.config().jellyfin["user_id"]
        raw = item_id.removeprefix(PREFIX_JELLYFIN)
        item = self.jf(f"/Users/{quote(user)}/Items/{quote(raw)}")
        if not isinstance(item, dict):
            return None
        meta = self.jf_meta(item, type_)
        if type_ == "series":
            episodes = self.jf(f"/Shows/{quote(raw)}/Episodes", {"UserId": user,
                                                                   "Fields": "Overview"})
            meta["videos"] = [
                {"id": f"{item_id}:{ep.get('ParentIndexNumber')}:{ep.get('IndexNumber')}",
                 "season": ep.get("ParentIndexNumber"), "episode": ep.get("IndexNumber"),
                 "title": ep.get("Name") or "", "overview": ep.get("Overview") or "",
                 "jellyfin_id": ep.get("Id")}
                for ep in (episodes or {}).get("Items") or []
                if isinstance(ep, dict) and isinstance(ep.get("ParentIndexNumber"), int)
                and isinstance(ep.get("IndexNumber"), int)]
        return meta

    def jf_streams(self, type_: str, item_id: str) -> list[dict[str, Any]]:
        raw = item_id.removeprefix(PREFIX_JELLYFIN)
        target = raw
        if type_ == "series":
            series, _, rest = raw.partition(":")
            meta = self.jf_meta_full("series", PREFIX_JELLYFIN + series) or {}
            target = next((str(video.get("jellyfin_id")) for video in meta.get("videos") or []
                           if video["id"] == item_id), "")
            if not target:
                return []
        server = self.config().jellyfin["server"]
        return [{"name": "Jellyfin", "title": "Direct play",
                 "url": f"{server}/Videos/{quote(target)}/stream?static=true",
                 "behaviorHints": {"notWebReady": True, "proxyHeaders": {
                     "request": {"Authorization": self.jf_auth()}}}}]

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
                return {"metas": [] if skip else self.local_catalog(type_)}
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
            return {"subtitles": self.local_subtitles(item_id) if local else []}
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
                    elif len(parts) == 2 and parts[0] in ("file", "subfile"):
                        self.send_file(parts[0] == "subfile", parts[1])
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

            def send_file(self, subtitles: bool, key: str) -> None:
                path = source.path_for(key, subtitles)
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
