import json
import re
from collections.abc import Iterator
from copy import deepcopy
from pathlib import Path
from threading import Event
from unittest.mock import Mock, call

import pytest
import requests

from src.addons import AddonClient, AddonError
from src.db import CINEMETA, Addon, Database

BASE = "https://example.test/config"
URL = BASE + "/manifest.json"
MANIFEST = {
    "id": "test.addon", "name": "Test Addon", "version": "1.0.0",
    "resources": ["catalog", "meta", {"name": "stream", "types": ["series"],
                                      "idPrefixes": ["custom:"]}],
    "types": ["movie", "series"], "idPrefixes": ["tt"],
    "catalogs": [{"type": "movie", "id": "top", "extra": [
        {"name": "search"}, {"name": "skip"}, {"name": "genre", "isRequired": True},
    ]}],
}


@pytest.fixture
def http() -> Mock:
    return Mock(spec=requests.Session)


def response(data: object) -> Mock:
    reply = Mock(spec=requests.Response)
    reply.json.side_effect = lambda: deepcopy(data)
    return reply


@pytest.fixture
def client(http: Mock) -> Iterator[AddonClient]:
    client = AddonClient(http)
    yield client
    client.close()


def test_manifest_fetch_and_normalization(client: AddonClient, http: Mock) -> None:
    http.get.return_value = response(MANIFEST)
    assert client.fetch_manifest("  stremio://EXAMPLE.test/config/manifest.json  ") == MANIFEST
    http.get.assert_called_once_with(URL, timeout=10)


@pytest.mark.parametrize("value", ["ftp://example.test/manifest.json", BASE,
                                  URL + "#fragment", "https://:443/manifest.json"])
def test_invalid_urls(client: AddonClient, http: Mock, value: str) -> None:
    with pytest.raises(AddonError, match="ending in /manifest.json"):
        client.fetch_manifest(value)
    http.get.assert_not_called()


@pytest.mark.parametrize("field,value", [
    ("name", ""), ("types", "movie"), ("catalogs", [{}]), ("idPrefixes", [1]),
    ("resources", [{"name": "stream", "types": "series"}]),
])
def test_invalid_manifests(client: AddonClient, http: Mock, field: str, value: object) -> None:
    http.get.return_value = response(dict(MANIFEST, **{field: value}))
    with pytest.raises(AddonError, match="invalid manifest"):
        client.fetch_manifest(URL)


def test_resources(client: AddonClient, http: Mock) -> None:
    episode = {"id": "tt123:1:2", "season": 1, "episode": 2}
    meta = {"id": "tt123", "videos": [episode]}
    streams = [
        {"url": "https://video.test/play", "behaviorHints": {
            "proxyHeaders": {"request": {"Referer": BASE}},
        }},
        {"ytId": "video"}, {"infoHash": "abc", "fileIdx": 1},
        {"externalUrl": "https://video.test/external"},
    ]
    http.get.side_effect = [
        response({"metas": []}), response({"metas": [meta]}), response({"meta": meta}),
        response({"streams": streams}),
    ]
    assert client.catalog(URL, "movie", "top") == []
    assert client.catalog(URL, "movie", "top", {
        "search": "a & b/é", "skip": 0, "genre": "Sci-Fi",
    }) == [meta]
    assert client.meta(URL, "series", "tt123") == meta
    assert client.streams(URL, "series", episode["id"]) == streams
    assert http.get.call_args_list == [
        call(BASE + "/catalog/movie/top.json", timeout=10),
        call(BASE + "/catalog/movie/top/genre=Sci-Fi&search=a%20%26%20b%2F%C3%A9&skip=0.json",
             timeout=10),
        call(BASE + "/meta/series/tt123.json", timeout=10),
        call(BASE + "/stream/series/tt123:1:2.json", timeout=10),
    ]


@pytest.mark.parametrize("method,key,ttl", [
    ("catalog", "metas", 1800), ("meta", "meta", 21600), ("streams", "streams", 300),
])
def test_cache_expiry(http: Mock, method: str, key: str, ttl: int) -> None:
    clock = Mock(return_value=0)
    client = AddonClient(http, clock=clock)
    value = {"id": "tt123"}
    data = value if method == "meta" else [value]
    http.get.side_effect = [response({}), response({key: data}), response({key: data})]
    fetch = getattr(client, method)
    try:
        with pytest.raises(AddonError, match="invalid"):
            fetch(URL, "movie", "tt123")
        result = fetch(URL, "movie", "tt123")
        (result if method == "meta" else result[0])["id"] = "changed"
        clock.return_value = ttl - 1
        assert fetch(URL, "movie", "tt123") == data
        assert http.get.call_count == 2
        clock.return_value = ttl
        assert fetch(URL, "movie", "tt123") == data
        assert http.get.call_count == 3
    finally:
        client.close()


def test_catalog_retry_refreshes_an_empty_cached_response(client: AddonClient, http: Mock) -> None:
    http.get.side_effect = [response({"metas": []}), response({"metas": [{"id": "tt123"}]})]
    assert client.catalog(URL, "movie", "top") == []
    assert client.catalog(URL, "movie", "top") == []
    assert client.catalog(URL, "movie", "top", refresh=True) == [{"id": "tt123"}]
    assert client.catalog(URL, "movie", "top") == [{"id": "tt123"}]
    assert http.get.call_count == 2


def test_parallel_results_and_error_isolation(client: AddonClient, http: Mock) -> None:
    started, release = Event(), Event()

    def get(url: str, *, timeout: int) -> Mock:
        assert timeout == 10
        if url.startswith(BASE + "/"):
            started.set()
            assert release.wait(3)
            raise requests.Timeout()
        assert started.wait(3)
        return response({"streams": []})

    http.get.side_effect = get
    addons = [
        Addon(1, URL, json.dumps(MANIFEST), 0, True),
        Addon(2, "https://fast.test/manifest.json",
              json.dumps(dict(MANIFEST, name="Fast")), 1, True),
        Addon(3, "https://disabled.test/manifest.json", None, 2, False),
        Addon(4, "https://wrong-type.test/manifest.json",
              json.dumps(dict(MANIFEST, resources=[{"name": "stream", "types": ["movie"]}])),
              3, True),
    ]
    results = client.query(addons, "stream", "series", "custom:1:2")
    try:
        fast = next(results)
        assert (fast.position, fast.name, fast.data, fast.error) == (1, "Fast", [], None)
    finally:
        release.set()
    slow, = results
    assert (slow.position, slow.name) == (0, MANIFEST["name"])
    assert isinstance(slow.error, AddonError)
    assert http.get.call_count == 2


def test_discovery_and_filters(client: AddonClient, http: Mock) -> None:
    http.get.side_effect = [response(MANIFEST), response({"meta": {"id": "tt123"}})]
    addon = Addon(1, URL, None, 0, True)
    result, = client.query([addon], "meta", "movie", "tt123")
    assert result.data == {"id": "tt123"}
    cached = Addon(1, URL, json.dumps(MANIFEST), 0, True)
    assert list(client.query([cached], "meta", "movie", "other:123")) == []
    assert list(client.query([cached], "stream", "series", "tt123:1:2")) == []
    assert list(client.query([cached], "catalog", "movie", "unknown")) == []
    assert list(client.query([cached], "catalog", "movie", "top", {"search": "x"})) == []
    assert http.get.call_count == 2

    http.get.side_effect = None
    http.get.return_value = response({"metas": []})
    result, = client.query([cached], "catalog", "movie", "top", {"genre": "Drama"})
    assert result.data == []


def test_addon_management_is_profile_scoped(tmp_path: Path) -> None:
    db = Database(tmp_path / "db.sqlite")
    first, = db.initialize()
    other = db.add_profile("Other")
    profile = db.for_profile(first.id)
    default, = profile.list_addons()
    assert default.url == CINEMETA and default.enabled
    encoded = json.dumps(MANIFEST)
    profile.update_addon_manifest(default, encoded)
    profile.install_addon(URL, encoded)
    _, new = profile.list_addons()
    profile.move_addon(new.id, -1)
    profile.toggle_addon(new.id)
    profile.install_addon(URL, encoded)
    assert [(a.url, a.enabled) for a in profile.list_addons()] == [(URL, False), (CINEMETA, True)]
    profile.delete_addon(CINEMETA)
    assert [a.url for a in profile.list_addons()] == [URL]
    assert [a.url for a in db.for_profile(other.id).list_addons()] == [CINEMETA]


def test_search_queries_all_eligible_catalogs(client: AddonClient, http: Mock) -> None:
    catalogs = [
        {"type": "movie", "id": "movies", "extra": [{"name": "search", "isRequired": True}]},
        {"type": "series", "id": "series", "extraSupported": ["search"]},
        {"type": "movie", "id": "legacy", "extraRequired": ["search"]},
        {"type": "movie", "id": "popular"},
        MANIFEST["catalogs"][0],  # Requires genre as well as search.
    ]
    manifest = dict(MANIFEST, catalogs=catalogs)
    http.get.side_effect = lambda url, **_: (
        response(manifest) if url == URL else response({"metas": [{"id": url.split("/")[-2]}]})
    )
    addons = [
        Addon(1, URL, None, 0, True),
        Addon(2, "https://disabled.test/manifest.json", json.dumps(manifest), 1, False),
    ]

    results = sorted(client.search(addons, "a & b", Event()))
    assert [(type_, data) for _, type_, _, data in results] == [
        ("movie", [{"id": "movies"}]),
        ("series", [{"id": "series"}]),
        ("movie", [{"id": "legacy"}]),
    ]
    assert {request.args[0] for request in http.get.call_args_list} == {
        URL,
        BASE + "/catalog/movie/movies/search=a%20%26%20b.json",
        BASE + "/catalog/series/series/search=a%20%26%20b.json",
        BASE + "/catalog/movie/legacy/search=a%20%26%20b.json",
    }


@pytest.mark.parametrize("status,text", [
    (403, "refused the request (HTTP 403)"), (404, "no addon at this address"),
    (429, "rate-limiting"), (503, "having problems"), (418, "answered HTTP 418"),
])
def test_http_errors_are_specific(status, text):
    http = Mock(spec=requests.Session)
    http.get.return_value = Mock(ok=False, status_code=status)
    with pytest.raises(AddonError, match=re.escape(text)):
        AddonClient(http).fetch_manifest("https://addon.example/abc/manifest.json")


def test_transport_and_html_errors():
    http = Mock(spec=requests.Session)
    http.get.side_effect = requests.ConnectionError("dns")
    with pytest.raises(AddonError, match="Couldn't reach addon.example"):
        AddonClient(http).fetch_manifest("https://addon.example/manifest.json")
    http.get.side_effect = requests.Timeout()
    with pytest.raises(AddonError, match="didn't answer within 10 seconds"):
        AddonClient(http).fetch_manifest("https://addon.example/manifest.json")
    http.get.side_effect = None
    page = Mock(ok=True, status_code=200, headers={"Content-Type": "text/html"})
    page.json.side_effect = ValueError("not json")
    http.get.return_value = page
    with pytest.raises(AddonError, match="web page instead of addon data"):
        AddonClient(http).fetch_manifest("https://addon.example/configure/manifest.json")


def test_default_session_identifies_as_stremio():
    client = AddonClient()
    try:
        assert "StremioShell" in client._session.headers["User-Agent"]
        assert "python-requests" not in client._session.headers["User-Agent"]
    finally:
        client.close()


def test_subtitles_resource(monkeypatch):
    from src.addons import AddonClient, AddonError

    client = AddonClient()
    urls = []

    def fake_get(url):
        urls.append(url)
        return {"subtitles": [{"id": "1", "url": "https://s/1.srt", "lang": "eng"}]}

    monkeypatch.setattr(client, "_get", fake_get)
    subs = client.subtitles("https://opensubtitles.test/manifest.json", "series", "tt1:1:2")
    assert subs[0]["lang"] == "eng"
    assert urls == ["https://opensubtitles.test/subtitles/series/tt1:1:2.json"]
    monkeypatch.setattr(client, "_get", lambda url: {"subtitles": "nope"})
    try:
        client.subtitles("https://other.test/manifest.json", "movie", "tt2")
    except AddonError:
        pass
    else:
        raise AssertionError("invalid subtitles response accepted")
    client.close()


def test_display_configure_and_duplicates():
    from src.addons import configure_url, display_url, duplicate
    from src.db import Addon

    secret = "https://torrentio.test/realdebrid=SECRETKEY|sort=qualitysize/manifest.json"
    assert display_url(secret) == "torrentio.test/…/manifest.json"
    assert "SECRET" not in display_url(secret)
    assert display_url("https://v3-cinemeta.strem.io/manifest.json") == \
        "v3-cinemeta.strem.io/manifest.json"
    assert display_url("https://a.test/manifest.json?key=1") == "a.test/…/manifest.json"
    assert configure_url({"behaviorHints": {"configurable": True}}, secret) == \
        "https://torrentio.test/realdebrid=SECRETKEY|sort=qualitysize/configure"
    assert configure_url({"behaviorHints": {}}, secret) == ""
    assert configure_url(None, secret) == ""
    stored = '{"id": "com.stremio.torrentio", "name": "Torrentio", "version": "1", ' \
             '"types": [], "resources": [], "catalogs": []}'
    installed = [Addon(1, "https://torrentio.test/a/manifest.json", stored, 0, True)]
    manifest = {"id": "com.stremio.torrentio"}
    assert duplicate(installed, manifest, "https://torrentio.test/b/manifest.json").id == 1
    assert duplicate(installed, manifest, "https://torrentio.test/a/manifest.json") is None
    assert duplicate(installed, {"id": "other"}, "https://x/manifest.json") is None


def test_health_check_and_timeout(monkeypatch):
    from src.addons import AddonClient, AddonError

    client = AddonClient()
    good = {"id": "a", "name": "A", "version": "1", "types": ["movie"], "resources": [],
            "catalogs": []}
    monkeypatch.setattr(client, "_get", lambda url: good)
    assert client.check("https://a.test/manifest.json").ok

    def broken(url):
        raise AddonError("a.test didn't answer within 5 seconds.")

    monkeypatch.setattr(client, "_get", broken)
    health = client.check("https://a.test/manifest.json")
    assert not health.ok and health.label.startswith("a.test didn't answer")
    client.close()


def test_meta_disk_cache(tmp_path, monkeypatch):
    from src.addons import AddonClient

    calls = []
    client = AddonClient(disk_dir=tmp_path)

    def fake_get(url):
        calls.append(url)
        return {"meta": {"id": "tt1", "type": "movie", "name": "Movie"}}

    monkeypatch.setattr(client, "_get", fake_get)
    assert client.meta("https://m.test/manifest.json", "movie", "tt1")["name"] == "Movie"
    client.close()
    again = AddonClient(disk_dir=tmp_path)  # a new start: no network for the same title
    monkeypatch.setattr(again, "_get", fake_get)
    assert again.meta("https://m.test/manifest.json", "movie", "tt1")["name"] == "Movie"
    assert len(calls) == 1
    again.clear_disk_cache()
    assert list(tmp_path.glob("*.json")) == []
    again.close()
