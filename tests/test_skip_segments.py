import requests

from src.skip_segments import (
    MediaId, Segment, SkipPrefs, SkipProvider, active, chapter_segments, fits, parse_aniskip,
    parse_introdb,
)

INTRODB = {"imdb_id": "tt0903747", "season": 1, "episode": 1,
           "intro": {"start_sec": 2.5, "end_sec": 58, "confidence": 0.9},
           "recap": None, "outro": {"start_sec": 2700, "end_sec": 2810},
           "post_credits": None, "no_recap": True}
ANISKIP = {"found": True, "results": [
    {"interval": {"start_time": 90.5, "end_time": 180.0}, "skip_type": "op"},
    {"interval": {"start_time": 1321.0, "end_time": 1401.2}, "skip_type": "ed"},
    {"interval": {"start_time": 5, "end_time": 4}, "skip_type": "op"},  # invalid
]}


class Response:
    def __init__(self, data, status=200):
        self.data, self.status_code = data, status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class Session:
    def __init__(self, responses):
        self.responses, self.calls = responses, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        result = self.responses.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        pass


def test_parsers():
    assert parse_introdb(INTRODB) == [Segment("intro", 2.5, 58.0, "IntroDB"),
                                      Segment("credits", 2700.0, 2810.0, "IntroDB")]
    assert [item.kind for item in parse_aniskip(ANISKIP)] == ["opening", "ending"]
    assert parse_aniskip({"found": False, "results": []}) == []
    assert parse_introdb("nope") == [] and parse_introdb({"intro": {"start_sec": "1"}}) == []


def test_ids():
    assert MediaId("series", "tt1", "tt1:2:3").imdb() == ("tt1", 2, 3)
    assert MediaId("movie", "tt9", "").imdb() == ("tt9", None, None)
    assert MediaId("series", "kitsu:1", "kitsu:1:4").imdb() is None
    assert MediaId("series", "mal:52299", "mal:52299:7").mal() == (52299, 7)
    assert MediaId("series", "kitsu:1", "kitsu:1:4").mal() is None  # no guessed mapping


def test_chapters_fit_and_active():
    chapters = [(0, "Recap"), (60, "Opening"), (150, "Episode"), (1300, "Ending")]
    segments = chapter_segments(chapters, 1420)
    assert [(item.kind, item.start, item.end) for item in segments] == [
        ("recap", 0, 60), ("opening", 60, 150), ("ending", 1300, 1419)]
    assert fits(parse_introdb(INTRODB), 1500) == [parse_introdb(INTRODB)[0]]  # outro too late
    prefs = SkipPrefs()
    assert active(segments, 70, prefs).label == "Skip opening"
    assert active(segments, 1350, SkipPrefs(credits=False)) is None
    assert active(segments, 70, SkipPrefs(mode="Off")) is None
    assert active(segments, 149.8, prefs) is None  # not offered in the last half second


def test_prefs():
    assert SkipPrefs.load({"mode": "x", "online": 0}) == SkipPrefs()
    prefs = SkipPrefs.load({"mode": "Automatic", "credits": False})
    assert SkipPrefs.load(prefs.dump()) == prefs
    assert SkipPrefs().for_series("Off").mode == "Off"
    assert SkipPrefs().for_series(None).mode == "Button"


def test_provider_requests_and_caches(tmp_path):
    now = [1000.0]
    session = Session([Response(INTRODB), Response(ANISKIP), requests.ConnectionError()])
    provider = SkipProvider(tmp_path, session, clock=lambda: now[0])
    episode = MediaId("series", "tt0903747", "tt0903747:1:1")
    assert len(provider.lookup(episode)) == 2
    assert session.calls[0] == ("https://api.introdb.app/segments",
                                {"imdb_id": "tt0903747", "season": 1, "episode": 1})
    assert len(provider.lookup(episode)) == 2 and len(session.calls) == 1  # cached
    assert len(SkipProvider(tmp_path, Session([]), clock=lambda: now[0]).lookup(episode)) == 2
    anime = MediaId("series", "mal:52299", "mal:52299:7")
    assert [item.kind for item in provider.lookup(anime)] == ["opening", "ending"]
    assert session.calls[1] == ("https://api.aniskip.com/v1/skip-times/52299/7",
                                [("types", "op"), ("types", "ed")])
    # Network errors are not cached; unsupported ids make no request.
    assert provider.lookup(MediaId("movie", "tt5", "")) == []
    assert provider.lookup(MediaId("series", "kitsu:1", "kitsu:1:1")) == []
    assert len(session.calls) == 3
    now[0] += 8 * 24 * 3600
    session.responses.append(Response(None, 404))
    assert provider.lookup(episode) == []  # cache expired, asked again; 404 = no data
