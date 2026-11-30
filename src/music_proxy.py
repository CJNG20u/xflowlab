"""Deliver music media to local consumers without exposing server credentials."""
from __future__ import annotations

import hashlib
import hmac
import re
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
        self.key = secrets.token_bytes(32)
        self.grants: OrderedDict[str, tuple[str, str, int]] = OrderedDict()
        self.lock = Lock()

    def use_install_secret(self, value: str) -> None:
        with self.lock:
            self.key = hashlib.sha256(value.encode()).digest()
            self.grants.clear()

    def configure(self, profile: int | None, config: MusicServer) -> None:
        with self.lock:
            if self.profile == profile and self.config == config:
                return
            self.profile, self.config = profile, config
            self.grants.clear()
            self.salt = secrets.token_hex(16)

    def url(self, base: str, endpoint: str, item_id: str, bitrate: int = 0) -> str:
        if not base or not item_id or endpoint not in ("getCoverArt", "stream"):
            return ""
        with self.lock:
            if not self.config.server:
                return ""
            if endpoint == "getCoverArt":
                config = self.config
                scope = (self.profile, config.server, config.user, config.api_key)
            else:
                scope = (self.salt,)
            key = hmac.digest(self.key, repr((scope, endpoint, item_id, bitrate)).encode(),
                              "sha256").hex()[:32]
            self.grants[key] = endpoint, item_id, bitrate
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
        endpoint, item_id, bitrate = item
        if endpoint == "stream":
            self.stream(handler, config, salt, item_id, bitrate)
            return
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


    def stream(self, handler: BaseHTTPRequestHandler, config: MusicServer, salt: str,
               item_id: str, bitrate: int) -> None:
        byte_range = handler.headers.get("Range", "")
        headers = {"Accept-Encoding": "identity"}
        if re.fullmatch(r"bytes=[0-9]{0,19}-[0-9]{0,19}", byte_range):
            headers["Range"] = byte_range
        values = {"id": item_id}
        if bitrate:
            values["maxBitRate"] = bitrate
        else:
            values["format"] = "raw"
        response_started = False
        try:
            with SubsonicClient(config) as client, client.request(
                    "stream", values, headers=headers) as response:
                kind = response.headers.get("Content-Type", "").split(";", 1)[0]
                if kind and not kind.startswith("audio/") and kind not in (
                        "application/octet-stream", "application/ogg"):
                    raise MusicError("The music server did not return audio.")
                with self.lock:
                    if self.salt != salt:
                        raise MusicError("The music profile changed.")
                handler.send_response(response.status_code)
                handler.send_header("Content-Type", kind or "application/octet-stream")
                length = response.headers.get("Content-Length", "")
                if re.fullmatch(r"[0-9]{1,19}", length):
                    handler.send_header("Content-Length", length)
                else:
                    handler.send_header("Connection", "close")
                    handler.close_connection = True
                content_range = response.headers.get("Content-Range", "")
                if re.fullmatch(r"bytes [0-9]+-[0-9]+/[0-9*]+", content_range):
                    handler.send_header("Content-Range", content_range)
                if response.headers.get("Accept-Ranges") == "bytes":
                    handler.send_header("Accept-Ranges", "bytes")
                response_started = True
                handler.end_headers()
                for chunk in response.iter_content(65536):
                    with self.lock:
                        if self.salt != salt:
                            handler.close_connection = True
                            return
                    handler.wfile.write(chunk)
        except (MusicError, OSError, requests.RequestException):
            if response_started:
                handler.close_connection = True
            else:
                handler.send_error(502)
