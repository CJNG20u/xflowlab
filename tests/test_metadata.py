import pytest

from src.metadata import MetadataError, MetadataPrefs, TmdbClient, extract, merge, valid_key

DETAILS = {
    "id": 603, "overview": "A hacker.", "backdrop_path": "/bg.jpg", "poster_path": "/p.jpg",
    "vote_average": 8.24, "runtime": 136, "genres": [{"name": "Action"}],
    "belongs_to_collection": {"name": "The Matrix Collection"},
    "production_companies": [{"name": "Warner Bros."}],
    "images": {"logos": [{"file_path": "/fr.png", "iso_639_1": "fr"},
                         {"file_path": "/en.png", "iso_639_1": "en"}]},
    "videos": {"results": [{"site": "YouTube", "type": "Teaser", "key": "t1"},
                           {"site": "YouTube", "type": "Trailer", "key": "tr", "official": True}]},
    "credits": {"cast": [{"name": "Keanu Reeves"}], "crew": [
        {"name": "Lana Wachowski", "job": "Director"}, {"name": "X", "job": "Writer"}]},
    "release_dates": {"results": [{"iso_3166_1": "US", "release_dates": [
        {"certification": ""}, {"certification": "R"}]}]},
}


class Session:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        status, data = self.responses.pop(0)

        class Response:
            status_code = status
            ok = status < 400

            def json(self):
                return data

        return Response()

    def close(self):
        pass


def test_extract_and_merge():
    extra = extract(DETAILS, "movie")
    assert extra["certification"] == "R" and extra["tmdbRating"] == "8.2"
    assert extra["logo"].endswith("/w500/en.png") and extra["trailer"] == "tr"
    assert extra["director"] == ["Lana Wachowski"] and extra["collection"].startswith("The")
    meta = {"id": "tt0133093", "description": "From Cinemeta", "background": "https://c/bg"}
    merged = merge(meta, extra, "Addon first")
    assert merged["description"] == "From Cinemeta" and merged["background"] == "https://c/bg"
    assert merged["certification"] == "R"
    assert merge(meta, extra, "TMDB first")["background"].endswith("/original/bg.jpg")


def test_prefs_and_mask():
    assert MetadataPrefs.load({"tmdb_key": "short"}).tmdb_key == ""
    prefs = MetadataPrefs.load({"tmdb_key": "a" * 32, "artwork": "TMDB first"})
    assert prefs.masked == "•••• aaaa" and "a" * 8 not in prefs.masked
    assert MetadataPrefs.load(prefs.dump()) == prefs
    assert valid_key("eyJhbGciOiJIUzI1NiJ9.abc.def") and not valid_key("bad key!")


def test_client_auth_cache_and_errors(tmp_path):
    session = Session((200, {"movie_results": [{"id": 603}]}), (200, DETAILS))
    client = TmdbClient(tmp_path, session, clock=lambda: 1000)
    assert client.enrich("k" * 32, "movie", "tt0133093")["certification"] == "R"
    url, params, headers = session.calls[0]
    assert url.endswith("/find/tt0133093") and params["api_key"] == "k" * 32
    assert params["external_source"] == "imdb_id" and "Authorization" not in headers
    assert session.calls[1][1]["append_to_response"].startswith("images,videos,credits")
    assert client.enrich("k" * 32, "movie", "tt0133093")["trailer"] == "tr"  # cached
    assert len(session.calls) == 2
    token = TmdbClient(tmp_path, Session((200, {"tv_results": []})))
    assert token.enrich("t" * 200, "series", "tt9999999") == {}
    assert token.session.calls[0][2]["Authorization"] == "Bearer " + "t" * 200
    assert client.enrich("k" * 32, "movie", "kitsu:1") == {}  # not an IMDb id: no request
    bad = TmdbClient(tmp_path, Session((401, {})))
    with pytest.raises(MetadataError, match="rejected the key"):
        bad.enrich("k" * 32, "movie", "tt1111111")


def test_trailer_id_prefers_addon_then_tmdb():
    from src.metadata import trailer_id
    assert trailer_id({"trailerStreams": [{"title": "x", "ytId": "FVI84Dfx2-I"}],
                       "trailer": "TMDBtrailer1"}) == "FVI84Dfx2-I"
    assert trailer_id({"trailers": [{"source": "nope?", "type": "Trailer"},
                                    {"source": "Clip0000001", "type": "Clip"},
                                    {"source": "d0XTFAMmhrE", "type": "Trailer"}]}) == "d0XTFAMmhrE"
    assert trailer_id({"trailer": "L0fw0WzFaBM"}) == "L0fw0WzFaBM"
    assert trailer_id({"trailer": "bad id with spaces"}) == ""
    assert trailer_id({}) == ""
