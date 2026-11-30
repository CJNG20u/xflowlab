import http.client
import json
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from src.local_source import (
    Config, LocalSource, identity, manifest, parse_name,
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
    server = LocalSource(lambda: config, "s3cret")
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
    status, headers, body = get(source, url, {"Range": "bytes=20-"})
    assert status == 416 and headers["Content-Range"] == "bytes */10" and body == b""
    assert get(source, url)[2] == b"0123456789"
    subs = json.loads(get(source, f"{base}/subtitles/movie/{movies[0]['id']}.json")[2])
    assert subs["subtitles"][0]["lang"] == "en"
    assert get(source, urlsplit(subs["subtitles"][0]["url"]).path)[2].startswith(b"1\n")
    assert get(source, f"{base}/file/{'0' * 16}")[0] == 404


def test_identity_and_config(tmp_path):
    path = tmp_path / "legacy-local.json"
    path.write_text(json.dumps({"secret": "existing-secret", "device": "legacy-id"}))
    assert identity(path) == "existing-secret"
    first = identity(tmp_path / "local.json")
    assert identity(tmp_path / "local.json") == first
    assert (tmp_path / "local.json").stat().st_mode & 0o077 == 0
    assert manifest(Config()).get("catalogs") == []



def test_open_media_uses_configured_roots_and_regular_files(tmp_path):
    import os

    from src.local_source import open_media

    media = tmp_path / "media"
    media.mkdir()
    public = media / "movie.mkv"
    public.write_bytes(b"media")
    private = tmp_path / "outside.mkv"
    private.write_bytes(b"outside root")
    link = media / "elsewhere.mkv"
    link.symlink_to(private)
    with open_media(public, [str(media)]) as stream:
        assert stream.read() == b"media"
    with pytest.raises(FileNotFoundError):
        open_media(link, [str(media)])
    fifo = media / "pipe.mkv"
    os.mkfifo(fifo)
    with pytest.raises(OSError, match="regular file"):
        open_media(fifo, [str(media)])
