"""Subsonic REST requests. Call on a worker and keep credentials inside this module's requests."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import requests

SETTING = "music_server"
API_VERSION = "1.13.0"
MAX_JSON = 2 * 1024 * 1024
TIMEOUT = (4, 10)


class MusicError(ValueError):
    pass


def server_url(value: str) -> str:
    value = value.strip()
    try:
        parsed = urlsplit(value)
        port = parsed.port
        if (parsed.scheme in ("https", "http") and parsed.hostname
                and parsed.username is None and parsed.password is None
                and not parsed.query and not parsed.fragment and port != 0
                and not any(char.isspace() or ord(char) < 32 or char == "\\" for char in value)):
            path = parsed.path.rstrip("/").removesuffix("/rest")
            return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
    except ValueError:
        pass
    raise MusicError("Enter an HTTPS server URL, including any port and proxy path.")


@dataclass(frozen=True)
class MusicServer:
    server: str = field(default="", repr=False)
    user: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    api_key: str = field(default="", repr=False)
    allow_http: bool = False

    @classmethod
    def load(cls, raw: object) -> MusicServer:
        if not isinstance(raw, dict) or not raw.get("server"):
            return cls()
        try:
            config = cls.from_input(str(raw["server"]), str(raw.get("user") or ""),
                                    str(raw.get("password") or ""), str(raw.get("api_key") or ""),
                                    allow_http=raw.get("allow_http") is True)
        except MusicError:
            return cls()
        return config

    @classmethod
    def from_input(cls, server: str, user: str = "", password: str = "", api_key: str = "",
                   *, allow_http: bool = False) -> MusicServer:
        url = server_url(server)
        if url.startswith("http://") and not allow_http:
            raise MusicError("HTTP is unencrypted. Confirm HTTP use or enter an HTTPS address.")
        user, api_key = user.strip(), api_key.strip()
        if not (api_key or user and password) or (api_key and (user or password)):
            raise MusicError("Use a username and password, or a server-issued API key.")
        if any(len(value) > 512 or any(ord(c) < 32 for c in value)
               for value in (user, password, api_key)):
            raise MusicError("The music credentials contain unsupported characters.")
        return cls(url, user, password, api_key, allow_http and url.startswith("http://"))

    @property
    def host(self) -> str:
        return urlsplit(self.server).hostname or ""

    def dump(self) -> dict[str, object]:
        return asdict(self)


@dataclass(frozen=True)
class ServerInfo:
    api_version: str
    server_version: str
    open_subsonic: bool
    extensions: frozenset[str]


class SubsonicClient:
    """An authenticated client for one configuration, with a bounded connection retry."""

    def __init__(self, config: MusicServer, session: requests.Session | None = None) -> None:
        self.config = config
        self.session = session if session is not None else requests.Session()

    def __enter__(self) -> SubsonicClient:
        return self

    def __exit__(self, *_args: object) -> None:
        self.session.close()

    def parameters(self) -> dict[str, str]:
        config = self.config
        common = {"v": API_VERSION, "c": "xCinemaLab", "f": "json"}
        if config.api_key:
            return {**common, "apiKey": config.api_key}
        salt = secrets.token_hex(12)
        token = hashlib.md5((config.password + salt).encode(), usedforsecurity=False).hexdigest()
        return {**common, "u": config.user, "t": token, "s": salt}

    def request(self, endpoint: str, values: dict[str, Any] | None = None, *,
                retry: bool = True, headers: dict[str, str] | None = None) -> requests.Response:
        if not self.config.server or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", endpoint):
            raise MusicError("Configure a music server first.")
        url = f"{self.config.server}/rest/{endpoint}.view"
        attempts = 2 if retry else 1
        for attempt in range(attempts):
            has_retry = attempt + 1 < attempts
            try:
                response = self.session.get(url, params={**(values or {}), **self.parameters()},
                                            headers=headers, timeout=TIMEOUT, stream=True,
                                            allow_redirects=False)
            except requests.exceptions.SSLError:
                raise MusicError("The music server's HTTPS certificate could not be verified.") from None
            except requests.RequestException:
                if has_retry:
                    continue
                raise MusicError("Could not reach the music server.") from None
            if response.status_code in (200, 206):
                return response
            status = response.status_code
            response.close()
            if status in (502, 503, 504) and has_retry:
                continue
            if status in (401, 403):
                raise MusicError("The music server denied access. Check your credentials.")
            if status == 429:
                raise MusicError("The music server is rate limiting requests. Try again later.")
            if 300 <= status < 400:
                raise MusicError("A proxy redirected the music API. Use the direct REST server URL.")
            raise MusicError(f"The music server answered HTTP {status}.")
        raise MusicError("Could not reach the music server.")

    def call(self, endpoint: str, values: dict[str, Any] | None = None, *,
             retry: bool = True) -> dict[str, Any]:
        with self.request(endpoint, values, retry=retry) as response:
            payload = bytearray()
            try:
                for chunk in response.iter_content(65536):
                    if len(payload) + len(chunk) > MAX_JSON:
                        raise MusicError("The music server sent too much data.")
                    payload.extend(chunk)
                data = json.loads(payload)
            except (requests.RequestException, json.JSONDecodeError, UnicodeError):
                raise MusicError("The music server did not return a Subsonic response.") from None
        result = data.get("subsonic-response") if isinstance(data, dict) else None
        if not isinstance(result, dict):
            raise MusicError("The music server did not return a Subsonic response.")
        if result.get("status") != "ok":
            error = result.get("error")
            code = str(error.get("code")) if isinstance(error, dict) else ""
            messages = {"20": "The music API version is incompatible.",
                        "30": "The music server needs a newer Subsonic API version.",
                        "40": "The music server rejected the credentials.",
                        "41": "This server does not accept salted login tokens for this account.",
                        "50": "This music account lacks permission.",
                        "70": "The requested music item is unavailable."}
            raise MusicError(messages.get(code, "The music server could not complete this request."))
        return result

    def ping(self) -> ServerInfo:
        answer = self.call("ping")
        extensions = []
        if answer.get("openSubsonic") is True or self.config.api_key:
            try:
                data = self.call("getOpenSubsonicExtensions", retry=False)
                reported = data.get("openSubsonicExtensions")
                if isinstance(reported, list):
                    extensions = [item["name"] for item in reported[:64] if isinstance(item, dict)
                                  and isinstance(item.get("name"), str)
                                  and re.fullmatch(r"[A-Za-z0-9]{1,64}", item["name"])]
            except MusicError:
                pass
        return ServerInfo(str(answer.get("version") or "")[:64],
                          str(answer.get("serverVersion") or "")[:64],
                          answer.get("openSubsonic") is True, frozenset(extensions))
