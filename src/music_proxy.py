"""Deliver music media to local consumers without exposing server credentials."""
from __future__ import annotations

import hashlib
import secrets
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler
from threading import Lock

import requests

from .subsonic import MusicError, MusicServer, SubsonicClient

MAX_COVER = 8 * 1024 * 1024


class MusicProxy:
    def __init__(self) -> None:
        self.config = MusicServer()
        self.profile = None
        self.salt = ""
        self.grants: OrderedDict[str, tuple[str, str]] = OrderedDict()
        self.lock = Lock()

    def configure(self, profile: int | None, config: MusicServer) -> None:
        with self.lock:
            if self.profile == profile and self.config == config:
                return
            self.profile, self.config = profile, config
            self.grants.clear()
            self.salt = secrets.token_hex(16)

    def url(self, base: str, endpoint: str, item_id: str) -> str:
        if not base or not item_id or endpoint != "getCoverArt":
            return ""
        with self.lock:
            if not self.config.server:
                return ""
            key = hashlib.sha256(f"{self.salt}:{endpoint}:{item_id}".encode()).hexdigest()[:32]
            self.grants[key] = endpoint, item_id
            self.grants.move_to_end(key)
            if len(self.grants) > 512:
                self.grants.popitem(last=False)
        return f"{base}/music/{key}"

    def serve(self, handler: BaseHTTPRequestHandler, key: str) -> None:
        with self.lock:
            item = self.grants.get(key)
            config, salt = self.config, self.salt
        if item is None or not config.server:
            handler.send_error(404)
            return
        endpoint, item_id = item
        try:
            with SubsonicClient(config) as client, client.request(
                    endpoint, {"id": item_id, "size": 512}) as response:
                content_type = response.headers.get("Content-Type", "")
                if not content_type.startswith("image/"):
                    raise MusicError("Invalid cover artwork.")
                data = bytearray()
                for chunk in response.iter_content(65536):
                    if len(data) + len(chunk) > MAX_COVER:
                        raise MusicError("Cover artwork is too large.")
                    data.extend(chunk)
        except (MusicError, requests.RequestException):
            handler.send_error(502)
            return
        with self.lock:
            current = self.salt == salt
        if not current:
            handler.send_error(404)
            return
        handler.send_response(200)
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        try:
            handler.wfile.write(data)
        except OSError:
            handler.close_connection = True
