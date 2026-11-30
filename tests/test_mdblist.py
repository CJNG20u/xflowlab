"""MDBList ratings contract, cache persistence and rate limiting with mocked HTTP."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import requests

from src.db import Database
from src.mdblist import API, CACHE, TTL, MDBListClient, RatingsError, RatingsPrefs, rating_line

KEY = "test_mdb_token"
BODY = {"ratings": [
    {"source": "tomatoes", "value": 97, "score": 97},
    {"source": "metacritic", "score": 0},
    {"source": "letterboxd", "value": 8, "score": 80},
    {"source": "tmdb", "score": 77},
    {"source": "letterboxd", "score": 101},
    {"source": "metacritic", "score": None},
    {"source": "tomatoes", "score": True},
]}


def response(status: int, body: object = None, **headers: str) -> Mock:
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.headers = headers
    result.json.return_value = body
    return result


class MDBListTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "cinema.db")
        self.profile = self.db.for_profile(self.db.initialize()[0].id)
        self.session = Mock(spec=requests.Session)
        self.clock = Mock(return_value=1_800_000_000)
        self.client = MDBListClient(self.session, self.clock)

    def test_ratings_and_persistent_profile_cache(self) -> None:
        self.session.get.side_effect = [response(200, BODY), response(404)]
        ratings = self.client.ratings(self.profile, KEY, "movie", "tt0073195")
        self.assertEqual(ratings, {"tomatoes": 97, "metacritic": 0, "letterboxd": 80})
        self.assertEqual(rating_line(ratings),
                         "Rotten Tomatoes 97% · Metacritic 0/100 · Letterboxd 4/5")
        self.session.get.assert_called_once_with(f"{API}/imdb/movie/tt0073195",
                                                params={"apikey": KEY}, timeout=6,
                                                allow_redirects=False)
        restarted = MDBListClient(self.session, self.clock)
        self.assertEqual(restarted.ratings(self.profile, KEY, "movie", "tt0073195"), ratings)
        self.assertNotIn(KEY, str(self.profile.get_setting(CACHE)))
        other = self.db.for_profile(self.db.add_profile("Other").id)
        self.assertEqual(restarted.ratings(other, KEY, "series", "tt0073195"), {})
        self.assertIn("/imdb/show/", self.session.get.call_args.args[0])
        self.assertEqual(restarted.ratings(other, KEY, "series", "tt0073195"), {})
        self.assertEqual(self.session.get.call_count, 2)

    def test_rate_limit_serves_stale_and_honors_retry_after(self) -> None:
        self.session.get.side_effect = [
            response(200, BODY), response(429, **{"Retry-After": "120"}), response(200, BODY),
        ]
        first = self.client.ratings(self.profile, KEY, "movie", "tt12")
        self.clock.return_value += TTL
        self.assertEqual(self.client.ratings(self.profile, KEY, "movie", "tt12"), first)
        with self.assertRaisesRegex(RatingsError, "rate limit"):
            self.client.ratings(self.profile, KEY, "movie", "tt13")
        self.assertEqual(self.session.get.call_count, 2)
        self.clock.return_value += 120
        self.assertEqual(self.client.ratings(self.profile, KEY, "movie", "tt13"), first)

    def test_errors_do_not_cache_or_disclose_keys(self) -> None:
        self.session.get.side_effect = [requests.Timeout(KEY), response(200, {"error": KEY})]
        with self.assertRaisesRegex(RatingsError, "^Could not reach MDBList\\.$"):
            self.client.ratings(self.profile, KEY, "movie", "tt12")
        with self.assertRaisesRegex(RatingsError, "^MDBList returned invalid ratings\\.$"):
            self.client.ratings(self.profile, KEY, "movie", "tt12")
        self.assertIsNone(self.profile.get_setting(CACHE))
        self.assertEqual(self.client.ratings(self.profile, "", "movie", "tt12"), {})
        self.assertEqual(self.client.ratings(self.profile, KEY, "movie", "tt12:1:2"), {})
        self.assertEqual(self.session.get.call_count, 2)

    def test_preferences_mask_and_round_trip(self) -> None:
        prefs = RatingsPrefs(KEY, hero=False)
        self.assertEqual(RatingsPrefs.load(prefs.dump()), prefs)
        self.assertEqual(prefs.masked, "•••• oken")
        self.assertEqual(RatingsPrefs.load({"api_key": "url://token"}), RatingsPrefs())
