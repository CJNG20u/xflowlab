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

import hashlib
import logging
from pathlib import Path

import requests

from .http_client import ResourceSession
from .db import Addon

Json = dict[str, Any]
Resource = Literal["catalog", "meta", "stream", "subtitles"]
Extras = Mapping[str, str | int]
log = logging.getLogger(__name__)
TIMEOUT = 10
TIMEOUTS = (5, 10, 15, 20, 30)
TIMEOUT_SETTING = "addon_timeout"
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


def display_url(url: str) -> str:
    """An addon link safe to show on screen: configured links often hold API keys or debrid
    tokens in the path or query, so only the host and the manifest name are shown."""
    try:
        parts = urlsplit(url.strip().replace("stremio://", "https://", 1))
    except ValueError:
        return "invalid link"
    if not parts.hostname:
        return "invalid link"
    path = parts.path.removesuffix(MANIFEST_PATH).strip("/")
    hidden = "/…" if path or parts.query else ""
    return f"{parts.hostname or ''}{hidden}{MANIFEST_PATH}"


def configure_url(manifest: Json | None, url: str) -> str:
    """The addon's own configuration page, when its manifest says it has one."""
    hints = manifest.get("behaviorHints") if isinstance(manifest, dict) else None
    if not isinstance(hints, dict) or not hints.get("configurable"):
        return ""
    return manifest_url(url).removesuffix(MANIFEST_PATH) + "/configure"


def duplicate(addons: Iterable[Addon], manifest: Json, url: str) -> Addon | None:
    """An installed addon with the same manifest id (another copy of the same addon)."""
    for addon in addons:
        if addon.url == url:
            continue
        stored = stored_manifest(addon)
        if stored is not None and stored.get("id") == manifest.get("id"):
            return addon
    return None


@dataclass(frozen=True)
class Health:
    ok: bool
    ms: int
    message: str

    @property
    def label(self) -> str:
        return f"Working · {self.ms} ms" if self.ok else self.message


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
class SearchSource:
    position: tuple[int, int]
    type: str
    name: str
    url: str
    catalog_id: str
    paged: bool = False
    skip: int = 0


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
                 clock: Callable[[], float] = time.monotonic,
                 disk_dir: Path | None = None) -> None:
        self._session = session if session is not None else ResourceSession()
        if session is None:
            self._session.headers.update(HEADERS)
        self._clock = clock
        self._cache: OrderedDict[str, tuple[float, Any]] = OrderedDict()
        self._lock = Lock()
        self._pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="addons")
        self.timeout = TIMEOUT
        # Metadata survives restarts here (meta answers only; they change rarely).
        self.disk_dir = disk_dir

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)
        self._session.close()

    def _get(self, url: str) -> Json:
        host = urlsplit(url).hostname or "the addon"
        try:
            response = self._session.get(url, timeout=self.timeout)
        except requests.Timeout as error:
            log.warning("Addon request to %s timed out", host)
            raise AddonError(f"{host} didn't answer within {self.timeout} seconds. "
                             "Try again in a moment.") from error
        except requests.RequestException as error:
            log.warning("Addon request to %s failed (%s)", host, type(error).__name__)
            raise AddonError(f"Couldn't reach {host}. Check the address and the "
                             "internet connection.") from None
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
        local = urlsplit(base).hostname == "127.0.0.1" and (
            item_id.startswith("xcllocal:") or
            item_id in ("local-movies", "local-series"))
        with self._lock:
            cached = self._cache.get(url)
            if not refresh and not local and cached is not None and self._clock() < cached[0]:
                self._cache.move_to_end(url)
                return deepcopy(cached[1])
            self._cache.pop(url, None)
        key = {"catalog": "metas", "meta": "meta", "stream": "streams",
               "subtitles": "subtitles"}[resource]
        if resource == "meta" and not refresh and not local:
            stored = self._disk_read(url)
            if stored is not None:
                return stored
        response = self._get(url)
        data = response.get(key)
        if resource == "meta":
            valid = key in response and (data is None or isinstance(data, dict))
        else:
            valid = isinstance(data, list) and all(isinstance(item, dict) for item in data)
        if not valid:
            raise AddonError(f"The addon returned an invalid {resource} response.")
        if resource == "meta" and data is not None and not local:
            self._disk_write(url, data)
        if local:
            return data
        with self._lock:
            self._cache[url] = (self._clock() + TTL[resource], deepcopy(data))
            self._cache.move_to_end(url)
            if len(self._cache) > 256:
                self._cache.popitem(last=False)
        return data

    def _disk_path(self, url: str) -> Path | None:
        if self.disk_dir is None:
            return None
        return self.disk_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + ".json")

    def _disk_read(self, url: str) -> Any:
        path = self._disk_path(url)
        if path is None:
            return None
        try:
            entry = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("expires", 0) < time.time():
            return None
        data = entry.get("data")
        return data if isinstance(data, dict) else None

    def _disk_write(self, url: str, data: Any) -> None:
        path = self._disk_path(url)
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"expires": time.time() + TTL["meta"], "data": data}))
            files = sorted(path.parent.glob("*.json"), key=lambda item: item.stat().st_mtime)
            for old in files[:-2000]:  # keep the newest 2000 titles
                old.unlink(missing_ok=True)
        except OSError:
            log.debug("Could not write the metadata cache")

    def clear_disk_cache(self) -> None:
        if self.disk_dir is not None and self.disk_dir.is_dir():
            for path in self.disk_dir.glob("*.json"):
                path.unlink(missing_ok=True)

    def check(self, url: str) -> Health:
        """Fetch the manifest fresh and time it."""
        start = time.monotonic()
        try:
            validate_manifest(self._get(manifest_url(url)))
        except AddonError as error:
            return Health(False, int((time.monotonic() - start) * 1000), str(error))
        return Health(True, int((time.monotonic() - start) * 1000), "")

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
        """Compatibility iterator for consumers that only need the first page."""
        for source, result in self.search_pages(addons, query, cancelled, refresh=refresh):
            yield source.position, source.type, source.name, result

    def search_pages(self, addons: Iterable[Addon], query: str, cancelled: Event, *,
                     sources: Iterable[SearchSource] | None = None,
                     type_: str = "", refresh: bool = False
                     ) -> Iterator[tuple[SearchSource, list[Json] | AddonError]]:
        """Yield search pages as providers finish, with independent catalog cursors."""
        def manifest(addon: Addon) -> Json:
            return stored_manifest(addon) or self.fetch_manifest(addon.url)

        manifests = {}
        catalogs = {}

        def request(source: SearchSource) -> None:
            extras: dict[str, str | int] = {"search": query}
            if source.skip:
                extras["skip"] = source.skip
            job = self._pool.submit(self.catalog, source.url, source.type, source.catalog_id,
                                    extras, refresh=refresh)
            catalogs[job] = source

        try:
            if sources is not None:
                for source in sources:
                    if not cancelled.is_set():
                        request(source)
            else:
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
                            yield SearchSource((index, -1), "", addon.url, addon.url, ""), error
                            continue
                        for offset, catalog in enumerate(search_catalogs(data, query)):
                            if type_ and catalog["type"] != type_:
                                continue
                            paged = _supports(data, "catalog", catalog["type"], catalog["id"],
                                              {"search": query, "skip": 1})
                            request(SearchSource((index, offset), catalog["type"], data["name"],
                                                 addon.url, catalog["id"], paged))
                    else:
                        source = catalogs.pop(future)
                        try:
                            result = future.result()
                        except AddonError as error:
                            result = error
                        yield source, result
        finally:
            for future in [*manifests, *catalogs]:
                future.cancel()


def find_meta(client: AddonClient, addons: list[Addon], type_: str, item_id: str,
              *, refresh: bool = False) -> Json:
    results = client.query(addons, "meta", type_, item_id, refresh=refresh)
    error = None
    try:
        for result in results:
            if isinstance(result.data, dict) and result.data:
                return {**result.data, "id": item_id, "type": type_}
            if result.error:
                error = result.error
    finally:
        results.close()
    if error is not None:
        raise error
    return {}
