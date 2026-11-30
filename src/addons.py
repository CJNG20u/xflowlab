"""Stremio HTTP transport. Call blocking methods and consume query iterators off the UI thread."""
from __future__ import annotations

import json
import time
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from copy import deepcopy
from dataclasses import dataclass
from threading import Event, Lock
from typing import Any, Literal
from urllib.parse import quote, urlencode, urlsplit, urlunsplit

import logging

import requests

from .db import Addon

Json = dict[str, Any]
Resource = Literal["catalog", "meta", "stream", "subtitles"]
Extras = Mapping[str, str | int]
log = logging.getLogger(__name__)
TIMEOUT = 10
TTL = {"catalog": 30 * 60, "meta": 6 * 3600, "stream": 5 * 60, "subtitles": 30 * 60}
MANIFEST_PATH = "/manifest.json"


class AddonError(ValueError):
    """A user-facing addon protocol or transport error."""


# Addons are built for Stremio, and some hosts reject other clients or library user agents
# ("python-requests/x"), so requests identify as the Stremio desktop app.
STREMIO_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "QtWebEngine/5.15.2 Chrome/83.0.4103.122 Safari/537.36 StremioShell/4.4.168"
)
HEADERS = {
    "User-Agent": STREMIO_USER_AGENT,
    "Accept": "application/json, text/plain, */*",
}


def http_error(host: str, status: int) -> str:
    if status in (401, 403):
        return (f"{host} refused the request (HTTP {status}). If the link contains an API key or "
                "configuration, copy it again from the addon's configure page.")
    if status == 404:
        return f"{host} has no addon at this address (HTTP 404). Check the link."
    if status == 429:
        return f"{host} is rate-limiting requests (HTTP 429). Try again in a minute."
    if status >= 500:
        return f"{host} is having problems (HTTP {status}). Try again later."
    return f"{host} answered HTTP {status}."


def manifest_url(value: str) -> str:
    value = value.strip()
    if value.lower().startswith("stremio://"):
        value = "https://" + value[len("stremio://"):]
    try:
        parts = urlsplit(value)
        parts.port  # Validate explicit ports.
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None
                and parts.password is None and parts.path.endswith(MANIFEST_PATH)
                and not parts.query and not parts.fragment
                and not any(char.isspace() or ord(char) < 32 for char in value)):
            return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, "", ""))
    except ValueError:
        pass
    raise AddonError("Enter an HTTP, HTTPS or Stremio URL ending in /manifest.json.")


def _string(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value: object) -> bool:
    return isinstance(value, list) and all(_string(item) for item in value)


def validate_manifest(data: object) -> Json:
    error = AddonError("The addon returned an invalid manifest.")
    if not isinstance(data, dict) or not all(
        _string(data.get(key)) for key in ("id", "name", "version")
    ):
        raise error
    if not _strings(data.get("types")) or not _strings(data.get("idPrefixes", [])):
        raise error
    resources = data.get("resources")
    if not isinstance(resources, list):
        raise error
    for item in resources:
        if _string(item):
            continue
        if (not isinstance(item, dict) or not _string(item.get("name"))
                or not _strings(item.get("types", []))
                or not _strings(item.get("idPrefixes", []))):
            raise error
    catalogs = data.get("catalogs")
    if not isinstance(catalogs, list):
        raise error
    for catalog in catalogs:
        if (not isinstance(catalog, dict) or not _string(catalog.get("id"))
                or not _string(catalog.get("type"))):
            raise error
        extras = catalog.get("extra", [])
        if not isinstance(extras, list) or not all(
            isinstance(extra, dict) and _string(extra.get("name")) for extra in extras
        ):
            raise error
        if not all(_strings(catalog.get(key, [])) for key in ("extraSupported", "extraRequired")):
            raise error
    return data


def stored_manifest(addon: Addon) -> Json | None:
    if addon.manifest_json is not None:
        try:
            return validate_manifest(json.loads(addon.manifest_json))
        except ValueError:
            pass
    return None


def _supports(manifest: Json, resource: Resource, type_: str, item_id: str,
              extras: Extras | None) -> bool:
    for item in manifest["resources"]:
        rule = {"name": item} if isinstance(item, str) else item
        if rule["name"] != resource or type_ not in rule.get("types", manifest["types"]):
            continue
        prefixes = rule.get("idPrefixes", manifest.get("idPrefixes", []))
        if resource != "catalog":
            if not prefixes or item_id.startswith(tuple(prefixes)):
                return True
            continue
        for catalog in manifest["catalogs"]:
            if (catalog["type"], catalog["id"]) != (type_, item_id):
                continue
            declared = catalog.get("extra", [])
            supported = set(catalog.get("extraSupported", [])) | {e["name"] for e in declared}
            required = set(catalog.get("extraRequired", [])) | {
                e["name"] for e in declared if e.get("isRequired")
            }
            if required <= set(extras or {}) <= supported | required:
                return True
    return False


def home_catalogs(manifest: Json) -> Iterator[Json]:
    for catalog in manifest["catalogs"]:
        if _supports(manifest, "catalog", catalog["type"], catalog["id"], None):
            yield catalog


def search_catalogs(manifest: Json, query: str) -> Iterator[Json]:
    for catalog in manifest["catalogs"]:
        if _supports(manifest, "catalog", catalog["type"], catalog["id"], {"search": query}):
            yield catalog


@dataclass(frozen=True)
class AddonResult:
    # Deliver completions immediately. Use position to place each group in addon order.
    position: int
    addon: Addon
    name: str
    data: list[Json] | Json | None = None
    error: AddonError | None = None


class AddonClient:
    def __init__(self, session: requests.Session | None = None, *,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._session = session if session is not None else requests.Session()
        if session is None:
            self._session.headers.update(HEADERS)
        self._clock = clock
        self._cache: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="addons")

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
        self._session.close()

    def _get(self, url: str) -> Json:
        host = urlsplit(url).hostname or "the addon"
        try:
            response = self._session.get(url, timeout=TIMEOUT)
        except requests.Timeout as error:
            log.warning("Addon request to %s timed out", host)
            raise AddonError(f"{host} didn't answer within {TIMEOUT} seconds. "
                             "Try again in a moment.") from error
        except requests.RequestException as error:
            log.warning("Addon request to %s failed: %s", host, error)
            raise AddonError(f"Couldn't reach {host}. Check the address and the "
                             "internet connection.") from error
        if not response.ok:
            log.warning("Addon %s answered HTTP %s", host, response.status_code)
            raise AddonError(http_error(host, response.status_code))
        try:
            data = response.json()
        except ValueError as error:
            log.warning("Addon %s returned non-JSON (%s)", host,
                        response.headers.get("Content-Type", "unknown type"))
            raise AddonError(f"{host} sent a web page instead of addon data. Use the addon's "
                             "install link that ends in /manifest.json.") from error
        if not isinstance(data, dict):
            raise AddonError("The addon returned an invalid response.")
        return data

    def fetch_manifest(self, value: str) -> Json:
        return validate_manifest(self._get(manifest_url(value)))

    def _resource(self, value: str, resource: Resource, type_: str, item_id: str,
                  extras: Extras | None = None, *, refresh: bool = False) -> Any:
        base = manifest_url(value).removesuffix(MANIFEST_PATH)
        path = "/".join(quote(part, safe=":") for part in (resource, type_, item_id))
        if extras:
            path += "/" + urlencode(sorted(extras.items()), quote_via=quote)
        url = f"{base}/{path}.json"
        with self._lock:
            cached = self._cache.get(url)
            if not refresh and cached is not None and self._clock() < cached[0]:
                self._cache.move_to_end(url)
                return deepcopy(cached[1])
            self._cache.pop(url, None)
        key = {"catalog": "metas", "meta": "meta", "stream": "streams",
               "subtitles": "subtitles"}[resource]
        response = self._get(url)
        data = response.get(key)
        if resource == "meta":
            valid = key in response and (data is None or isinstance(data, dict))
        else:
            valid = isinstance(data, list) and all(isinstance(item, dict) for item in data)
        if not valid:
            raise AddonError(f"The addon returned an invalid {resource} response.")
        with self._lock:
            self._cache[url] = (self._clock() + TTL[resource], deepcopy(data))
            self._cache.move_to_end(url)
            if len(self._cache) > 256:
                self._cache.popitem(last=False)
        return data

    def catalog(self, url: str, type_: str, catalog_id: str,
                extras: Extras | None = None, *, refresh: bool = False) -> list[Json]:
        return self._resource(url, "catalog", type_, catalog_id, extras, refresh=refresh)

    def meta(self, url: str, type_: str, item_id: str) -> Json | None:
        return self._resource(url, "meta", type_, item_id)

    def streams(self, url: str, type_: str, video_id: str) -> list[Json]:
        return self._resource(url, "stream", type_, video_id)

    def subtitles(self, url: str, type_: str, video_id: str) -> list[Json]:
        return self._resource(url, "subtitles", type_, video_id)

    def query(self, addons: Iterable[Addon], resource: Resource, type_: str,
              item_id: str, extras: Extras | None = None, *,
              refresh: bool = False) -> Iterator[AddonResult]:
        """Query an installed-order list and yield completions with their display positions."""
        def ask(position: int, addon: Addon) -> AddonResult | None:
            name = addon.url
            try:
                manifest = stored_manifest(addon) or self.fetch_manifest(addon.url)
                name = manifest["name"]
                if _supports(manifest, resource, type_, item_id, extras):
                    data = self._resource(addon.url, resource, type_, item_id, extras, refresh=refresh)
                    return AddonResult(position, addon, name, data)
            except AddonError as error:
                return AddonResult(position, addon, name, error=error)
            return None

        pending = [self._pool.submit(ask, position, addon)
                   for position, addon in enumerate(addons) if addon.enabled]
        try:
            for future in as_completed(pending):
                result = future.result()
                if result is not None:
                    yield result
        finally:
            for future in pending:
                future.cancel()

    def search(self, addons: Iterable[Addon], query: str,
               cancelled: Event, *, refresh: bool = False
               ) -> Iterator[tuple[tuple[int, int], str, str, list[Json] | AddonError]]:
        """Discover catalogs and yield each response as soon as it arrives."""
        def manifest(addon: Addon) -> Json:
            return stored_manifest(addon) or self.fetch_manifest(addon.url)

        manifests = {}
        catalogs = {}
        try:
            for index, addon in enumerate(addons):
                if addon.enabled and not cancelled.is_set():
                    manifests[self._pool.submit(manifest, addon)] = index, addon
            while (manifests or catalogs) and not cancelled.is_set():
                ready, _ = wait([*manifests, *catalogs], timeout=0.1, return_when=FIRST_COMPLETED)
                for future in ready:
                    if cancelled.is_set():
                        return
                    if future in manifests:
                        index, addon = manifests.pop(future)
                        try:
                            data = future.result()
                        except AddonError as error:
                            yield (index, -1), "", addon.url, error
                            continue
                        for offset, catalog in enumerate(search_catalogs(data, query)):
                            type_ = catalog["type"]
                            job = self._pool.submit(self.catalog, addon.url, type_, catalog["id"],
                                                    {"search": query}, refresh=refresh)
                            catalogs[job] = (index, offset), type_, data["name"]
                    else:
                        position, type_, name = catalogs.pop(future)
                        try:
                            result = future.result()
                        except AddonError as error:
                            result = error
                        yield position, type_, name, result
        finally:
            for future in [*manifests, *catalogs]:
                future.cancel()
