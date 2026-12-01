import json

import pytest

from src.addons import AddonClient
from src.db import Addon
from src.deep_links import TitleLink, parse, resolve
from src.metadata import MetadataError, MetadataPrefs, TmdbClient


@pytest.mark.parametrize(("uri", "expected"), [
    ("xflowlab://movie/tt0133093", TitleLink("movie", "tt0133093", None)),
    ("xflowlab://series/tt0944947", TitleLink("series", "tt0944947", None)),
    ("xflowlab://movie/tmdb/603", TitleLink("movie", None, "603")),
    ("xflowlab://series/tmdb/1399", TitleLink("series", None, "1399")),
])
def test_parse(uri: str, expected: TitleLink) -> None:
    assert parse(uri) == expected


@pytest.mark.parametrize("uri", [
    "https://movie/tt0133093", "xflowlab:///movie/tt0133093",
    "xflowlab://user@movie/tt0133093", "xflowlab://movie:80/tt0133093",
    "xflowlab://movie/tt0133093?key=a", "xflowlab://movie/tt0133093#x",
    "xflowlab://movie/%74t0133093", "xflowlab://movie/tt0133093:1:1",
    "xflowlab://movie/tmdb/../603", "xflowlab://movie/tmdb/６０３",
    "xflowlab://movie/tmdb/0", "xflowlab://movie/tmdb/99999999999",
    "xflowlab://movie/tt0133093\n", "xflowlab://movie/tt0133093/",
])
def test_reject_invalid_uri(uri: str) -> None:
    assert parse(uri) is None


@pytest.mark.parametrize(("uri", "key", "prefix", "endpoint", "item_id"), [
    ("xflowlab://movie/tt0133093", "", "tt", "", "tt0133093"),
    ("xflowlab://movie/tmdb/603", "user-key", "tt", "/movie/603/external_ids", "tt0133093"),
    ("xflowlab://series/tmdb/1399", "user-key", "tt", "/tv/1399/external_ids", "tt0133093"),
    ("xflowlab://movie/tmdb/603", "", "tmdb:", "", "tmdb:603"),
])
def test_resolution(tmp_path, monkeypatch, uri: str, key: str, prefix: str,
                    endpoint: str, item_id: str) -> None:
    link = parse(uri)
    assert link is not None
    manifest = json.dumps({"id": "test", "name": "Test", "version": "1",
                           "types": ["movie", "series"], "resources": ["meta"],
                           "idPrefixes": [prefix], "catalogs": []})
    addon = Addon(1, "https://test.example/manifest.json", manifest, 0, True)
    calls = []

    def provider(_client, supplied_key, path, params):
        calls.append(path)
        assert supplied_key == key and not params
        return {"imdb_id": "tt0133093"}

    def metadata(_client, url, resource, type_, queried_id, extras, *, refresh):
        assert (url, resource, type_, queried_id) == (addon.url, "meta", link.type, item_id)
        assert refresh
        return {"name": "Title"}

    monkeypatch.setattr(TmdbClient, "_get", provider)
    monkeypatch.setattr(AddonClient, "_resource", metadata)
    client, tmdb = AddonClient(), TmdbClient(tmp_path)
    try:
        assert resolve(link, [addon], client, tmdb, MetadataPrefs(tmdb_key=key), refresh=True) == {
            "id": item_id, "type": link.type, "name": "Title",
        }
        assert calls == ([endpoint] if endpoint else [])
    finally:
        client.close()
        tmdb.close()


def test_missing_metadata(tmp_path) -> None:
    client, tmdb = AddonClient(), TmdbClient(tmp_path)
    try:
        assert resolve(TitleLink("movie", "tt0133093", None), [], client, tmdb, MetadataPrefs()) == {}
        with pytest.raises(MetadataError, match="configure a TMDB key"):
            resolve(TitleLink("movie", None, "603"), [], client, tmdb, MetadataPrefs())
    finally:
        client.close()
        tmdb.close()


def test_tmdb_external_ids_cache_and_rate_limit(tmp_path) -> None:
    from unittest.mock import Mock

    import requests

    session = Mock()
    response = Mock(status_code=200, ok=True)
    response.json.return_value = {"imdb_id": "tt0133093"}
    limited = Mock(status_code=429, headers={"Retry-After": "2"})
    session.get.side_effect = [response, limited, requests.Timeout(), response]
    now = 100.0
    client = TmdbClient(tmp_path, session=session, clock=lambda: now)
    assert client.external_imdb_id("key", "movie", "603") == "tt0133093"
    assert client.external_imdb_id("key", "movie", "603") == "tt0133093"
    assert session.get.call_count == 1
    with pytest.raises(MetadataError, match="rate limiting"):
        client.external_imdb_id("key", "series", "603")
    with pytest.raises(MetadataError, match="rate limiting"):
        client.external_imdb_id("key", "series", "603")
    assert session.get.call_count == 2
    now += 2
    with pytest.raises(MetadataError, match="timed out"):
        client.external_imdb_id("key", "series", "603")
    assert client.external_imdb_id("key", "series", "603") == "tt0133093"
    assert session.get.call_count == 4
