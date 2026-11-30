"""Set up from phone: a short-lived web page on the local network for typing long things.

Started only from the TV (Settings → Content & Discovery → Set up from phone), stopped when the
dialog closes or after ``LIFETIME_S``. Security:

- Binds to the LAN address only; requests from non-private addresses are refused.
- The QR code carries a random one-time token. Opening it trades the token for an HttpOnly,
  SameSite=Strict session cookie; the token can't be reused.
- Every form carries a CSRF token tied to the session; sizes and fields are validated.
- Per-address rate limit; repeated bad tokens lock that address out.
- Nothing stored is ever shown (addon links, keys, tokens): the page only sends *new* values.
- Changes go to the TV, which shows them and applies them only after OK there.
- It's plain HTTP on your own network — the TV says so.

Standard library only (``http.server``).
"""
from __future__ import annotations

import html
import ipaddress
import logging
import re
import secrets
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .fanart import valid_key as valid_fanart_key
from .mdblist import valid_key as valid_mdblist_key
from .subsonic import MusicServer
from .trakt import TraktCredentials
from .metadata import ARTWORK, ARTWORK_LANGUAGES

log = logging.getLogger(__name__)

LIFETIME_S = 10 * 60
RATE_LIMIT = 40  # requests per minute per address
BAD_TOKEN_LIMIT = 8
MAX_CLIENTS = 64
MAX_BODY = 16 * 1024
RESOLUTIONS = ("", "Best available", "4K", "1440p", "1080p", "720p")


@dataclass(frozen=True)
class Changes:
    """What the phone asked for. Empty fields mean "leave as is"."""

    addons: tuple[str, ...] = ()
    audio_languages: str = ""
    subtitle_languages: str = ""
    resolution: str = ""
    tmdb_key: str = field(default="", repr=False)
    folders: tuple[str, ...] = ()
    simkl_client_id: str = field(default="", repr=False)
    fanart_key: str = field(default="", repr=False)
    artwork_priority: str = ""
    artwork_language: str = ""
    trakt: TraktCredentials = field(default_factory=TraktCredentials)
    mdblist_key: str = field(default="", repr=False)
    fanart_personal_key: str = field(default="", repr=False)
    music: MusicServer = field(default_factory=MusicServer)

    @property
    def empty(self) -> bool:
        return not (self.addons or self.audio_languages or self.subtitle_languages
                    or self.resolution or self.tmdb_key or self.folders
                    or self.simkl_client_id or self.fanart_key
                    or self.artwork_priority or self.artwork_language or self.trakt.client_id
                    or self.mdblist_key or self.fanart_personal_key or self.music.server)

    def summary(self) -> list[str]:
        lines = [f"Install addon: {display}" for display in self.addon_hosts()]
        if self.audio_languages:
            lines.append(f"Audio languages: {self.audio_languages}")
        if self.subtitle_languages:
            lines.append(f"Subtitle languages: {self.subtitle_languages}")
        if self.resolution:
            lines.append(f"Preferred resolution: {self.resolution}")
        if self.tmdb_key:
            lines.append(f"TMDB key ending in {self.tmdb_key[-4:]}")
        if self.fanart_key:
            lines.append(f"Fanart.tv key ending in {self.fanart_key[-4:]}")
        if self.fanart_personal_key:
            lines.append(f"Fanart.tv personal key ending in {self.fanart_personal_key[-4:]}")
        if self.artwork_priority:
            lines.append(f"Artwork priority: {self.artwork_priority}")
        if self.artwork_language:
            lines.append(f"Artwork language: {ARTWORK_LANGUAGES[self.artwork_language]}")
        lines += [f"Add media folder: {folder}" for folder in self.folders]
        if self.simkl_client_id:
            lines.append(f"Simkl client ID ending in {self.simkl_client_id[-4:]}")
        if self.trakt.client_id:
            lines.append(f"Trakt application ID ending in {self.trakt.client_id[-4:]}")
        if self.mdblist_key:
            lines.append(f"MDBList key ending in {self.mdblist_key[-4:]}")
        if self.music.server:
            lines.append(f"Connect music server at {self.music.host}" +
                         (" over unencrypted HTTP" if self.music.allow_http else ""))
        return lines

    def addon_hosts(self) -> list[str]:
        return [urlsplit(url.replace("stremio://", "https://", 1)).hostname or "link"
                for url in self.addons]


def parse_form(body: str) -> tuple[str, Changes]:
    """(csrf token, changes) from a submitted form; raises ValueError when invalid."""
    form = parse_qs(body, keep_blank_values=True, max_num_fields=20)

    def one(name: str, limit: int = 200) -> str:
        values = form.get(name, [""])
        if len(values) != 1 or len(values[0]) > limit:
            raise ValueError(f"Invalid field {name}")
        return values[0].strip()

    addons = []
    for line in one("addons", 8000).splitlines():
        line = line.strip()
        if not line:
            continue
        parts = urlsplit(line.replace("stremio://", "https://", 1))
        if parts.scheme not in ("http", "https") or not parts.hostname or len(line) > 2000:
            raise ValueError("Each addon must be an http(s) or stremio:// link.")
        addons.append(line)
    languages = []
    for name in ("audio", "subtitles"):
        value = one(name, 60)
        if value and not all(code.strip().isalpha() and len(code.strip()) <= 3
                             for code in value.split(",")):
            raise ValueError("Languages are 2–3 letter codes separated by commas (eng,spa).")
        languages.append(",".join(code.strip().lower() for code in value.split(",") if code))
    resolution = one("resolution", 20)
    if resolution not in RESOLUTIONS:
        raise ValueError("Unknown resolution.")
    tmdb = one("tmdb", 600) if "tmdb" in form else ""
    if tmdb and not re.fullmatch(r"[\w.\-]{16,512}", tmdb):
        raise ValueError("That doesn't look like a TMDB key or read access token.")
    fanart = one("fanart", 128)
    if fanart and not valid_fanart_key(fanart):
        raise ValueError("That doesn't look like a Fanart.tv project API key.")
    personal = one("fanart_personal", 128).strip()
    if personal and not valid_fanart_key(personal):
        raise ValueError("Enter a valid Fanart.tv personal API key.")
    priority, art_language = one("artwork", 30), one("artwork_language", 2)
    if priority and priority not in ARTWORK:
        raise ValueError("Unknown artwork priority.")
    if art_language and art_language not in ARTWORK_LANGUAGES:
        raise ValueError("Unknown artwork language.")
    folders = tuple(line.strip() for line in one("folders", 4000).splitlines()
                    if line.strip())[:20] if "folders" in form else ()
    if any(not folder.startswith(("/", "~")) for folder in folders):
        raise ValueError("Folders are full paths like /home/you/Videos.")
    simkl = one("simkl", 200).strip() if "simkl" in form else ""
    if simkl and not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", simkl):
        raise ValueError("That doesn't look like a Simkl client ID.")
    client_id, secret = one("trakt_id", 128).strip(), one("trakt_secret", 128).strip()
    trakt = TraktCredentials.load({"client_id": client_id, "secret": secret})
    if (client_id or secret) and not trakt.client_id:
        raise ValueError("Enter both Trakt application credentials.")
    mdblist = one("mdblist", 128).strip()
    if mdblist and not valid_mdblist_key(mdblist):
        raise ValueError("Enter a valid MDBList API key.")
    music_url = one("music_server", 512)
    music = MusicServer.from_input(
        music_url, one("music_user", 512), one("music_password", 512),
        one("music_key", 512), allow_http=one("music_http", 1) == "1",
    ) if music_url else MusicServer()
    return one("csrf", 100), Changes(
        addons=tuple(addons[:20]), audio_languages=languages[0], subtitle_languages=languages[1],
        resolution=resolution, tmdb_key=tmdb, folders=folders, simkl_client_id=simkl,
        fanart_key=fanart, artwork_priority=priority, artwork_language=art_language,
        trakt=trakt, mdblist_key=mdblist, fanart_personal_key=personal, music=music,
    )


def lan_address() -> str:
    """The address other devices on the network reach this PC at (no packets are sent)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # TEST-NET; connect() on UDP sends nothing
        address = ipaddress.ip_address(probe.getsockname()[0])
        return str(address) if address.is_private and not address.is_unspecified else "127.0.0.1"
    except OSError:
        return "127.0.0.1"
    finally:
        probe.close()


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>xCinemaLab setup</title><style>
input[type=checkbox]{{width:auto}}
body{{margin:0;background:#000;color:#f2f2f2;font:17px system-ui,sans-serif}}
main{{max-width:640px;margin:0 auto;padding:20px}}
section{{background:#1d2226;border-radius:24px;padding:18px;margin:14px 0}}
h1{{font-weight:400}} label{{display:block;margin:12px 0 6px;color:#a0a5a8}}
textarea,input,select{{width:100%;box-sizing:border-box;background:#050505;color:#f2f2f2;
border:2px solid #343b40;border-radius:16px;padding:12px;font:inherit}}
button{{width:100%;margin-top:18px;padding:14px;border:0;border-radius:999px;
background:#f2f2f2;color:#000;font:inherit}} p{{color:#a0a5a8}}</style></head><body><main>
<h1>xCinemaLab</h1><p>{notice}</p>
<form method="post" action="/apply"><input type="hidden" name="csrf" value="{csrf}">
<section><label for="addons">Install addons — one manifest link per line</label>
<textarea id="addons" name="addons" rows="4" placeholder="https://…/manifest.json"></textarea>
<p>Installed now: {installed}</p></section>
<section><label for="audio">Audio languages (e.g. eng,spa)</label>
<input id="audio" name="audio" autocomplete="off">
<label for="subtitles">Subtitle languages</label>
<input id="subtitles" name="subtitles" autocomplete="off">
<label for="resolution">Preferred stream resolution</label><select id="resolution"
name="resolution">{resolutions}</select></section>
<section><label for="tmdb">TMDB API key or read access token (optional)</label>
<input id="tmdb" name="tmdb" type="password" autocomplete="off">
<label for="fanart">Fanart.tv project API key (optional)</label>
<input id="fanart" name="fanart" type="password" autocomplete="off">
<label for="fanart_personal">Fanart.tv personal API key (optional)</label>
<input id="fanart_personal" name="fanart_personal" type="password" autocomplete="off">
<label for="artwork">Artwork priority</label>
<select id="artwork" name="artwork">{artwork}</select>
<label for="artwork_language">Artwork language</label>
<select id="artwork_language" name="artwork_language">{art_languages}</select>
<label for="mdblist">MDBList key (optional)</label>
<input id="mdblist" name="mdblist" type="password" autocomplete="off">
<p>API keys are never shown again after sending.</p></section>
<section><label for="trakt_id">Trakt application Client ID (optional)</label>
<input id="trakt_id" name="trakt_id" type="password" autocomplete="off">
<label for="trakt_secret">Trakt application Client Secret</label>
<input id="trakt_secret" name="trakt_secret" type="password" autocomplete="off">
<p>Create an application at trakt.tv/oauth/applications.</p></section>
<section><label for="simkl">Simkl client ID (optional; free app at simkl.com → Settings →
Developer, type "TV, devices &amp; command line")</label>
<input id="simkl" name="simkl" type="password" autocomplete="off"></section>
<section><label for="folders">Media folders on the PC — one path per line</label>
<textarea id="folders" name="folders" rows="2" placeholder="/home/you/Videos"></textarea></section>
<section><label for="music_server">Subsonic / OpenSubsonic server (optional)</label>
<input id="music_server" name="music_server" autocomplete="off" placeholder="https://music.example">
<label for="music_user">Music server username</label>
<input id="music_user" name="music_user" autocomplete="off">
<label for="music_password">Music server password</label>
<input id="music_password" name="music_password" type="password" autocomplete="off">
<label for="music_key">Server-issued API key (alternative to username and password)</label>
<input id="music_key" name="music_key" type="password" autocomplete="off">
<label><input name="music_http" type="checkbox" value="1">Allow unencrypted HTTP to the
music server on a trusted network</label></section>
<button type="submit">Send to the TV</button></form></main></body></html>"""


@dataclass
class Session:
    started: float
    token: str  # one-time link token ("" once used)
    cookie: str = ""
    csrf: str = ""
    hits: dict[str, list[float]] = field(default_factory=dict)
    bad: dict[str, int] = field(default_factory=dict)


class PhoneSetup:
    """One setup session. ``submit(changes)`` is called on a server thread."""

    def __init__(self, submit: Callable[[Changes], None], installed: list[str], *,
                 host: str | None = None, clock: Callable[[], float] = time.monotonic,
                 allow_loopback: bool = False) -> None:
        self.submit = submit
        self.installed = installed  # addon names only, never links
        self.clock = clock
        self.allow_loopback = allow_loopback
        self.lock = threading.Lock()
        self.session = Session(clock(), secrets.token_urlsafe(18))
        self.server = ThreadingHTTPServer((host or lan_address(), 0), self.handler())
        self.authority = f"{self.server.server_address[0]}:{self.server.server_port}"
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True,
                                       name="phone-setup")

    @property
    def url(self) -> str:
        return f"http://{self.authority}/?t={self.session.token}"

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    @property
    def expired(self) -> bool:
        return self.clock() - self.session.started > LIFETIME_S

    def handler(self) -> type[BaseHTTPRequestHandler]:
        setup = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "xCinemaLab"
            sys_version = ""

            def log_message(self, format: str, *args: object) -> None:
                return  # never log URLs (they carry the token)

            def setup(self) -> None:
                self.request.settimeout(5)
                super().setup()

            def allowed(self) -> bool:
                if self.headers.get_all("Host") != [setup.authority]:
                    return False
                address = self.client_address[0]
                try:
                    ip = ipaddress.ip_address(address)
                except ValueError:
                    return False
                if setup.expired or not (ip.is_private and (
                        not ip.is_loopback or setup.allow_loopback)):
                    return False
                if setup.session.bad.get(address, 0) >= BAD_TOKEN_LIMIT:
                    return False
                now = setup.clock()
                hits = [hit for hit in setup.session.hits.get(address, []) if now - hit < 60]
                if address not in setup.session.hits and len(setup.session.hits) >= MAX_CLIENTS:
                    expired = [client for client, times in setup.session.hits.items()
                               if now - times[-1] >= 60 and client not in setup.session.bad]
                    for client in expired:
                        del setup.session.hits[client]
                    if len(setup.session.hits) >= MAX_CLIENTS:
                        return False
                if len(hits) >= RATE_LIMIT:
                    return False
                setup.session.hits[address] = [*hits, now]
                return True

            def send(self, status: int, body: str, cookie: str = "") -> None:
                data = body.encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; style-src 'unsafe-inline'; "
                                 "form-action 'self'")
                if cookie:
                    self.send_header("Set-Cookie", f"xcl={cookie}; HttpOnly; SameSite=Strict; "
                                                   f"Path=/; Max-Age={LIFETIME_S}")
                self.end_headers()
                self.wfile.write(data)

            def has_cookie(self) -> bool:
                jar = SimpleCookie(self.headers.get("Cookie", ""))
                value = jar["xcl"].value if "xcl" in jar else ""
                return bool(setup.session.cookie) and secrets.compare_digest(
                    value.encode(), setup.session.cookie.encode())

            def page(self, notice: str, csrf: str, cookie: str = "") -> None:
                options = "".join(f'<option value="{value}">{value or "Leave as is"}</option>'
                                  for value in RESOLUTIONS)
                installed = ", ".join(html.escape(name) for name in setup.installed) or "none"
                unchanged = '<option value="">Leave as is</option>'
                artwork = unchanged + "".join(
                    f'<option value="{html.escape(name)}">{html.escape(name)}</option>'
                    for name in ARTWORK)
                art_languages = unchanged + "".join(
                    f'<option value="{code}">{html.escape(name)}</option>'
                    for code, name in ARTWORK_LANGUAGES.items())
                self.send(200, PAGE.format(notice=html.escape(notice), csrf=csrf,
                                           installed=installed, resolutions=options,
                                           artwork=artwork, art_languages=art_languages), cookie)

            def do_GET(self) -> None:  # noqa: N802
                try:
                    token = parse_qs(urlsplit(self.path).query).get("t", [""])[0]
                except ValueError:
                    self.send(400, "Invalid request.")
                    return
                cookie = ""
                csrf = ""
                session = setup.session
                with setup.lock:
                    if self.allowed():
                        if session.token and token and secrets.compare_digest(
                                token.encode(), session.token.encode()):
                            session.token = ""
                            session.cookie = cookie = secrets.token_urlsafe(24)
                            session.csrf = csrf = secrets.token_urlsafe(24)
                        elif self.has_cookie():
                            csrf = session.csrf
                        else:
                            address = self.client_address[0]
                            session.bad[address] = session.bad.get(address, 0) + 1
                if csrf:
                    self.page("Type here, then confirm on the TV. This page works for 10 "
                              "minutes and only on your home network.", csrf, cookie)
                else:
                    self.send(403, "This setup link is unavailable. Start Set up from phone "
                                   "on the TV again.")

            def do_POST(self) -> None:  # noqa: N802
                origin = self.headers.get_all("Origin")
                with setup.lock:
                    allowed = self.allowed() and self.has_cookie()
                if (not allowed or self.path != "/apply"
                        or origin not in (None, [f"http://{setup.authority}"])):
                    self.send(403, "Not available.")
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    length = 0
                if length > MAX_BODY:
                    self.send(413, "Too much text.")
                    return
                if length <= 0 or self.headers.get_content_type() != (
                        "application/x-www-form-urlencoded"):
                    self.send(400, "Invalid form.")
                    return
                body = self.rfile.read(length).decode("utf-8", "replace")
                session = setup.session
                try:
                    csrf, changes = parse_form(body)
                except ValueError as error:
                    with setup.lock:
                        current_csrf = session.csrf if self.has_cookie() else ""
                    if current_csrf:
                        self.page(str(error), current_csrf)
                    else:
                        self.send(403, "Not available.")
                    return
                with setup.lock:
                    valid = (not setup.expired and self.has_cookie() and secrets.compare_digest(
                        csrf.encode(), session.csrf.encode()))
                    if valid and not changes.empty:
                        session.cookie = session.csrf = ""
                if not valid:
                    self.send(403, "This form is out of date. Reload the page.")
                elif changes.empty:
                    self.page("Nothing to send — fill in at least one field.", csrf)
                else:
                    setup.submit(changes)
                    self.send(200, "Sent. Check the TV and press OK there to apply.")

        return Handler
