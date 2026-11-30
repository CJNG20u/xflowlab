"""Local video folders served by the built-in loopback Stremio addon."""
from __future__ import annotations

import hashlib
import json
import logging
import mimetypes
import os
import re
import secrets
import stat
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, BinaryIO
from urllib.parse import unquote, urlsplit

from . import local_metadata
from .music_proxy import MusicProxy

log = logging.getLogger(__name__)

SETTING = "local_media"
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


def open_media(path: Path, folders: list[str]) -> BinaryIO:
    """Open a regular media file inside a configured root, checking each path component."""
    resolved = path.resolve(strict=True)
    roots = (Path(folder).resolve() for folder in folders)
    if not any(resolved.is_relative_to(root) for root in roots):
        raise FileNotFoundError("Media file is outside configured folders.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(resolved.anchor, flags)
    try:
        for part in resolved.parts[1:-1]:
            child = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = child
        fd = os.open(resolved.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
    finally:
        os.close(directory)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("Media entry is not a regular file.")
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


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


@dataclass
class Config:
    folders: list[str] = field(default_factory=list)

    @classmethod
    def load(cls, stored: object) -> Config:
        data = stored if isinstance(stored, dict) else {}
        folders = [str(item) for item in data.get("folders") or [] if isinstance(item, str)]
        return cls(folders[:20])

    def dump(self) -> dict[str, Any]:
        return {"folders": self.folders}

    @property
    def active(self) -> bool:
        return bool(self.folders)


def manifest(config: Config) -> dict[str, Any]:
    catalogs = []
    if config.folders:
        catalogs += [{"type": "movie", "id": "local-movies", "name": "Local movies",
                      "extra": [{"name": "skip"}]},
                     {"type": "series", "id": "local-series", "name": "Local series",
                      "extra": [{"name": "skip"}]}]
    # Kept from before the xFlowLab rebrand: stored addon rows are matched by this id.
    return {"id": "io.github.cjng20u.xcinemalab.local", "version": "1.0.0",
            "name": "Local media", "types": ["movie", "series"],
            "idPrefixes": [PREFIX_LOCAL],
            "resources": ["catalog", "meta", "stream", "subtitles"], "catalogs": catalogs,
            "description": "Your own video files"}


class LocalSource:
    """The built-in addon server. ``config()`` returns the active profile's settings."""

    def __init__(self, config: Callable[[], Config], secret: str,
                 music: MusicProxy | None = None) -> None:
        self.config = config
        self.secret = secret
        self.music = music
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
            meta = local_metadata.read_nfo(nfos, "movie", self.open_file)
            art = local_metadata.artwork(directory, video.stem, own_folder, self.allowed)
        else:
            directory = local_metadata.series_directory(video)
            meta = local_metadata.read_nfo([directory / "tvshow.nfo"], "tvshow", self.open_file)
            own_folder = clean(directory.name).casefold().startswith(item.title.casefold())
            art = local_metadata.artwork(directory, "", own_folder, self.allowed)
        return {**meta, **{name: self.artwork_url(path) for name, path in art.items()}}

    def open_file(self, path: Path) -> BinaryIO:
        return open_media(path, self.config().folders)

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
                                             self.open_file)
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

    # -- HTTP ------------------------------------------------------------------ #

    def answer(self, resource: str, type_: str, item_id: str, extra: str) -> Any:
        config = self.config()
        local = item_id.startswith(PREFIX_LOCAL)
        if resource == "catalog":
            skip = 0
            match = re.search(r"skip=(\d+)", extra)
            if match:
                skip = int(match.group(1))
            if item_id.startswith("local-") and config.folders:
                return {"metas": self.local_catalog(type_, skip)}
            return {"metas": []}
        if resource == "meta":
            return {"meta": self.local_meta(type_, item_id) if local else None}
        if resource == "stream":
            return {"streams": self.local_streams(item_id) if local else []}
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
                    elif len(parts) == 2 and parts[0] in ("file", "subfile", "artwork"):
                        self.send_file(parts[0], parts[1])
                    elif len(parts) == 2 and parts[0] == "music" and source.music is not None:
                        source.music.serve(self, parts[1])
                    elif len(parts) >= 3 and parts[-1].endswith(".json"):
                        extra = parts[3].removesuffix(".json") if len(parts) == 4 else ""
                        item = parts[2].removesuffix(".json")
                        data = source.answer(parts[0], parts[1], item, extra)
                        self.json(200 if data is not None else 404, data or {})
                    else:
                        self.json(404, {"error": "not found"})
                except (OSError, ValueError):
                    log.exception("Local media request failed")
                    self.json(500, {"error": "failed"})

            def send_file(self, resource: str, key: str) -> None:
                if resource == "artwork":
                    with source.lock:
                        path = source.artwork_paths.get(key)
                else:
                    path = source.path_for(key, resource == "subfile")
                if path is None:
                    self.json(404, {"error": "not found"})
                    return
                try:
                    handle = source.open_file(Path(path))
                except (OSError, RuntimeError):
                    self.json(404, {"error": "not found"})
                    return
                with handle:
                    self.serve_media(handle, path, resource)

            def serve_media(self, handle: BinaryIO, path: str, resource: str) -> None:
                size = os.fstat(handle.fileno()).st_size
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
                        self.send_header("Content-Length", "0")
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
                try:
                    handle.seek(start)
                    remaining = end - start + 1
                    while remaining > 0:
                        chunk = handle.read(min(1 << 20, remaining))
                        if not chunk:
                            self.close_connection = True
                            break
                        self.wfile.write(chunk)
                        remaining -= len(chunk)
                except OSError:
                    self.close_connection = True

        return Handler


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)


def identity(path: Path) -> str:
    """Loopback addon secret for this install, kept in a private file."""
    try:
        data = json.loads(path.read_text()) if not path.is_symlink() else None
        if isinstance(data, dict) and data.get("secret"):
            return str(data["secret"])
    except (OSError, ValueError):
        pass
    data = {"secret": secrets.token_urlsafe(18)}
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as file:
            temporary = Path(file.name)
            try:
                json.dump(data, file)
                file.close()
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    except OSError:
        log.warning("Could not save the local addon identity")
    return data["secret"]
