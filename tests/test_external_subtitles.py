import os
from pathlib import Path

import pytest

from src.external_subtitles import (
    ExternalSubtitle, SubtitleCache, SubtitlePrefs, best, language, local_files, parse_addon,
    rank,
)

ITEMS = [
    {"id": "1", "url": "https://subs.test/1.srt", "lang": "eng"},
    {"id": "2-sdh", "url": "https://subs.test/2.srt", "lang": "eng"},
    {"id": "3", "url": "https://subs.test/3.vtt", "lang": "spa"},
    {"id": "4", "url": "javascript:alert(1)", "lang": "eng"},  # dropped
    {"id": "5", "url": "https://subs.test/5.srt", "lang": "por", "name": "Forced"},
    "junk",
]


def test_language_codes():
    assert language("eng") == language("English") == language("en-US") == "en"
    assert language("spa") == "es" and language("pob") == "pt" and language("") == ""
    assert language("xyz") == "xyz"  # unknown codes kept, never mapped to something else


def test_parse_and_labels():
    subs = parse_addon("OpenSubtitles v3", ITEMS)
    assert [sub.url[-5:] for sub in subs] == ["1.srt", "2.srt", "3.vtt", "5.srt"]
    assert subs[1].hearing_impaired and not subs[0].hearing_impaired
    assert subs[3].forced
    assert subs[1].label == "English · OpenSubtitles v3 · SDH"
    assert parse_addon("x", None) == []


def test_rank_and_best():
    subs = parse_addon("OS", ITEMS)
    assert best(subs, ["spa", "eng"], SubtitlePrefs()).lang == "es"
    assert best(subs, ["eng"], SubtitlePrefs(hearing_impaired="Prefer")).hearing_impaired
    assert not best(subs, ["eng"], SubtitlePrefs(hearing_impaired="Avoid")).hearing_impaired
    assert best(subs, ["fra"], SubtitlePrefs()) is None  # never a random language
    assert [sub.lang for sub in rank(subs, ["eng"], SubtitlePrefs())][:2] == ["en", "en"]


def test_prefs():
    assert SubtitlePrefs.load({"secondary": "Spanish", "hearing_impaired": "x"}) == \
        SubtitlePrefs(secondary="es")
    prefs = SubtitlePrefs(auto=False, hearing_impaired="Avoid", forced=False)
    assert SubtitlePrefs.load(prefs.dump()) == prefs


def test_local_files(tmp_path):
    (tmp_path / "Movie.2019.en.srt").write_text("1")
    (tmp_path / "Movie.2019.es.forced.ass").write_text("1")
    (tmp_path / "notes.txt").write_text("1")
    os.utime(tmp_path / "Movie.2019.en.srt", (1, 1))
    found = local_files([tmp_path, tmp_path / "missing"])
    assert [(sub.lang, sub.forced) for sub in found] == [("es", True), ("en", False)]
    assert found[0].source == "Local file" and "Movie.2019.es.forced.ass" in found[0].label


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.closed = True

    def raise_for_status(self):
        if self.status_code >= 400:
            raise OSError("HTTP error")

    def iter_content(self, size):
        yield self.data


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), 0

    def get(self, url, timeout=None, stream=False):
        self.calls += 1
        return self.responses.pop(0)


def test_cache(tmp_path):
    session = Session(Response(b"1\n00:00:01,000 --> 00:00:02,000\nHi\n"), Response(b""))
    cache = SubtitleCache(tmp_path, session)
    sub = ExternalSubtitle("https://subs.test/a.srt?x=1", "en", "OS")
    path = cache.fetch(sub)
    assert path.endswith(".srt") and open(path).read().startswith("1")
    assert cache.fetch(sub) == path and session.calls == 1  # cached
    with pytest.raises(OSError):
        cache.fetch(ExternalSubtitle("https://subs.test/empty.vtt", "en", "OS"))
    local = ExternalSubtitle("/home/me/Subtitles/x.srt", "en", "Local file", local=True)
    assert cache.fetch(local) == local.url



def test_addon_display_name_cannot_bypass_download(tmp_path):
    response = Response(b"subtitle")
    cache = SubtitleCache(tmp_path, Session(response))
    subtitle, = parse_addon("Local file", [{"url": "https://subs.test/file.srt"}])
    saved = Path(cache.fetch(subtitle))
    assert saved.read_bytes() == b"subtitle"
    assert saved.stat().st_mode & 0o777 == 0o600
    assert response.closed
