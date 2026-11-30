import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from src.local_source import (
    Config, LocalSource, identity, jellyfin_header, jellyfin_sign_in, manifest, parse_name,
)


def get(source, path, headers=None):
    parts = urlsplit(source.url)
    conn = http.client.HTTPConnection(parts.hostname, parts.port, timeout=5)
    conn.request("GET", path, headers=headers or {})
    response = conn.getresponse()
    body = response.read()
    conn.close()
    return response.status, dict(response.getheaders()), body


def test_parse_names():
    episode = parse_name(Path("/tv/Breaking.Bad.S01E02.1080p.mkv"))
    assert (episode.title, episode.season, episode.episode) == ("Breaking Bad", 1, 2)
    other = parse_name(Path("/tv/The Office/The Office 2x05 Halloween.mp4"))
    assert (other.title, other.season, other.episode) == ("The Office", 2, 5)
    movie = parse_name(Path("/movies/The.Matrix.1999.2160p.mkv"))
    assert (movie.title, movie.year, movie.season) == ("The Matrix", "1999", None)
    assert parse_name(Path("/m/home video.mp4")).title == "home video"


@pytest.fixture
def source(tmp_path):
    media = tmp_path / "media"
    (media / "Show").mkdir(parents=True)
    (media / "The.Matrix.1999.mkv").write_bytes(b"0123456789")
    (media / "The.Matrix.1999.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n")
    (media / "Show" / "Show.S01E01.mkv").write_bytes(b"episode")
    (tmp_path / "secret.txt").write_text("not media")
    config = Config([str(media)])
    server = LocalSource(lambda: config, "s3cret", "1.0", "device")
    yield server
    server.close()


def test_addon_protocol_and_files(source):
    base = urlsplit(source.url).path.removesuffix("/manifest.json")
    status, _, body = get(source, f"{base}/manifest.json")
    data = json.loads(body)
    assert status == 200 and [c["id"] for c in data["catalogs"]] == ["local-movies",
                                                                     "local-series"]
    assert get(source, "/wrong/manifest.json")[0] == 404  # the secret is required
    movies = json.loads(get(source, f"{base}/catalog/movie/local-movies.json")[2])["metas"]
    assert movies[0]["name"] == "The Matrix" and movies[0]["releaseInfo"] == "1999"
    shows = json.loads(get(source, f"{base}/catalog/series/local-series.json")[2])["metas"]
    meta = json.loads(get(source, f"{base}/meta/series/{shows[0]['id']}.json")[2])["meta"]
    assert meta["videos"][0]["season"] == 1
    streams = json.loads(get(source, f"{base}/stream/movie/{movies[0]['id']}.json")[2])
    url = urlsplit(streams["streams"][0]["url"]).path
    status, headers, body = get(source, url, {"Range": "bytes=2-5"})
    assert status == 206 and body == b"2345" and headers["Content-Range"] == "bytes 2-5/10"
    assert get(source, url)[2] == b"0123456789"
    subs = json.loads(get(source, f"{base}/subtitles/movie/{movies[0]['id']}.json")[2])
    assert subs["subtitles"][0]["lang"] == "en"
    assert get(source, urlsplit(subs["subtitles"][0]["url"]).path)[2].startswith(b"1\n")
    assert get(source, f"{base}/file/{'0' * 16}")[0] == 404


def test_identity_and_config(tmp_path):
    first = identity(tmp_path / "local.json")
    assert identity(tmp_path / "local.json") == first
    assert (tmp_path / "local.json").stat().st_mode & 0o077 == 0
    assert Config.load({"jellyfin": {"server": "x"}}).jellyfin == {}  # incomplete
    assert manifest(Config()).get("catalogs") == []
    assert 'Token="abc"' in jellyfin_header("d", "1", "abc")


class Session:
    def __init__(self, status, data):
        self.status, self.data, self.calls = status, data, []

    def close(self):
        pass

    def post(self, url, timeout=None, json=None, headers=None, allow_redirects=True):
        assert not allow_redirects
        self.calls.append((url, json, headers))
        session = self

        class Response:
            status_code = session.status
            ok = session.status < 400

            def json(self):
                return session.data

        return Response()


def test_jellyfin_sign_in():
    session = Session(200, {"AccessToken": "tok", "User": {"Id": "u1"}})
    result = jellyfin_sign_in(session, "http://jf:8096/", "me", "pw", "dev", "1.0")
    assert result == {"server": "http://jf:8096", "user": "me", "user_id": "u1", "token": "tok"}
    url, body, headers = session.calls[0]
    assert url == "http://jf:8096/Users/AuthenticateByName" and body == {"Username": "me",
                                                                         "Pw": "pw"}
    assert headers["Authorization"].startswith("MediaBrowser Client=")
    from src.local_source import JellyfinError
    with pytest.raises(JellyfinError, match="didn't accept"):
        jellyfin_sign_in(Session(401, {}), "http://jf", "me", "bad", "dev", "1")


def test_jellyfin_playback_report():
    session = Session(204, {})
    config = Config([], {"server": "http://jf", "user": "me", "user_id": "u1", "token": "tok"})
    source = LocalSource(lambda: config, "s", "1.0", "dev", session=session)
    try:
        assert source.report("start", "movie", "xcljf:abc", 12.5) == "abc"
        assert source.report("stop", "movie", "xcljf:abc", 60, "abc") == "abc"
        assert source.report("stop", "movie", "tt0133093", 60) == ""  # not a Jellyfin item
    finally:
        source.close()
    (start_url, start, start_headers), (stop_url, stop, _) = session.calls
    assert start_url == "http://jf/Sessions/Playing" and start["ItemId"] == "abc"
    assert start["PositionTicks"] == 125_000_000 and start["IsPaused"] is False
    assert stop_url == "http://jf/Sessions/Playing/Stopped" and stop == {
        "ItemId": "abc", "PositionTicks": 600_000_000}
    assert 'Token="tok"' in start_headers["Authorization"]
