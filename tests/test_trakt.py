"""Trakt behavior against mocked HTTP responses and a real profile database."""
from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from src.db import Database, Progress, TraktAuth
from src.home_rows import RowLayout
from src.trakt import API, Pending, TraktClient, TraktError, cached_snapshot, list_progress

OLD = "2026-11-28T21:30:00-05:00"
NEW = "2026-11-29T02:31:00Z"
MOVIE = {"title": "Movie", "ids": {"imdb": "tt01"}, "runtime": 100}
SHOW = {"title": "Show", "ids": {"imdb": "tt02"}}


def response(status: int, body: object = None, **headers: str) -> Mock:
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.headers = headers
    result.json.return_value = body
    return result


class TraktTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "cinema.db")
        self.profile = self.db.for_profile(self.db.initialize()[0].id)
        self.session = Mock(spec=requests.Session)
        self.client = TraktClient("client-id", "client-secret", self.session)

    def authorize(self, expires: int = 4_000_000_000) -> None:
        self.profile.set_trakt_auth(TraktAuth("access", "refresh", expires, "viewer"))

    def test_application_credentials_are_isolated_and_reset_only_their_account(self) -> None:
        from src.trakt import CREDENTIALS, TraktCredentials

        other = self.db.for_profile(self.db.add_profile("Other").id)
        first = TraktCredentials("client-a" * 4, "secret-a" * 4)
        second = TraktCredentials("client-b" * 4, "secret-b" * 4)
        first.save(self.profile)
        second.save(other)
        self.authorize()
        other.set_trakt_auth(self.profile.get_trakt_auth())
        first.save(self.profile)
        self.assertIsNotNone(self.profile.get_trakt_auth())
        self.assertEqual(TraktCredentials.load(other.get_setting(CREDENTIALS)), second)
        TraktCredentials().save(self.profile)
        self.assertIsNone(self.profile.get_setting(CREDENTIALS))
        self.assertIsNone(self.profile.get_trakt_auth())
        self.assertIsNotNone(other.get_trakt_auth())
        self.assertNotIn(second.secret, repr(second))
        self.assertFalse(TraktClient().configured)

    def test_application_id_connection_uses_user_key(self) -> None:
        self.session.request.return_value = response(200, [])
        self.client.test_connection()
        args = self.session.request.call_args
        self.assertEqual(args.kwargs["headers"]["trakt-api-key"], "client-id")
        self.assertNotIn("client-secret", str(args))

    def test_custom_lists_pagination_and_profile_cache(self) -> None:
        self.authorize()
        self.session.request.side_effect = [
            response(200, [{"ids": {"trakt": 5}, "name": "Weekend"}],
                     **{"X-Pagination-Page-Count": "2"}),
            response(200, [{"ids": {"trakt": 8}, "name": "Family"}]),
            response(200, []),
        ]
        expected = [("trakt-list:5", "Weekend · Trakt"), ("trakt-list:8", "Family · Trakt")]
        self.assertEqual(self.client.custom_lists(self.profile), expected)
        self.assertEqual(self.client.custom_lists(self.profile), expected)
        other = self.db.for_profile(self.db.add_profile("Other").id)
        other.set_trakt_auth(self.profile.get_trakt_auth())
        self.assertEqual(self.client.custom_lists(other), [])
        self.assertEqual(self.session.request.call_count, 3)
        first, second, _ = self.session.request.call_args_list
        self.assertEqual(first.args, ("GET", API + "/users/me/lists"))
        self.assertEqual(first.kwargs["params"], {"page": 1, "limit": 100})
        self.assertEqual(second.kwargs["params"], {"page": 2, "limit": 100})
        self.assertEqual(first.kwargs["headers"]["Authorization"], "Bearer access")
        self.profile.set_trakt_auth(None)
        self.assertEqual(self.client.custom_lists(self.profile), [])
        with self.assertRaisesRegex(TraktError, "Sign in"):
            self.client.custom_list_items(self.profile, "trakt-list:5", 1)

    def test_custom_list_items_order_empty_and_retry(self) -> None:
        self.authorize()
        self.session.request.side_effect = [
            response(503),
            response(200, [{"type": "show", "show": SHOW},
                           {"type": "movie", "movie": MOVIE},
                           {"type": "movie", "movie": MOVIE},
                           {"type": "episode", "show": SHOW},
                           {"type": "movie", "movie": {"ids": []}}],
                     **{"X-Pagination-Page-Count": "2"}),
            response(200, []),
        ]
        with self.assertRaisesRegex(TraktError, "503"):
            self.client.custom_list_items(self.profile, "trakt-list:5", 1)
        items, more = self.client.custom_list_items(self.profile, "trakt-list:5", 1)
        self.assertEqual([(item["type"], item["id"]) for item in items],
                         [("series", "tt02"), ("movie", "tt01")])
        self.assertTrue(more)
        self.assertEqual(self.client.custom_list_items(self.profile, "trakt-list:5", 2),
                         ([], False))
        self.assertEqual(self.session.request.call_args.args, ("GET", API + "/users/me/lists/5/items"))
        self.assertEqual(self.session.request.call_args.kwargs["params"], {"page": 2, "limit": 24})

    def test_trakt_row_preferences_round_trip_and_keep_missing_list(self) -> None:
        key = "trakt-list:5"
        default = RowLayout(order=(key, "continue", "watchlist"))
        self.assertFalse(default.visible(key))
        shown = default.toggled(key)
        moved = shown.moved(["continue", "watchlist"], "watchlist", -1)
        restored = RowLayout.load(moved.dump())
        self.assertTrue(restored.visible(key))
        self.assertEqual(restored.arrange(["continue", "watchlist", key]),
                         [key, "watchlist", "continue"])

    def test_sign_out_during_refresh_cannot_restore_tokens(self) -> None:
        self.authorize(0)

        def sign_out(*args: object, **kwargs: object) -> Mock:
            self.profile.set_trakt_auth(None)
            return response(200, {"access_token": "updated", "refresh_token": "updated-refresh",
                                  "created_at": 1_800_000_000, "expires_in": 3600})

        self.session.request.side_effect = sign_out
        with self.assertRaisesRegex(TraktError, "session changed"):
            self.client.custom_list_items(self.profile, "trakt-list:5", 1)
        self.assertIsNone(self.profile.get_trakt_auth())

    def test_device_code_and_polling(self) -> None:
        self.session.request.side_effect = [
            response(200, {"device_code": "private", "user_code": "ABCD1234",
                           "verification_url": "https://trakt.tv/activate",
                           "interval": 5, "expires_in": 90}),
            response(400),
            response(429, **{"Retry-After": "15"}),
            response(200, {"access_token": "access", "refresh_token": "refresh",
                           "created_at": 1_800_000_000, "expires_in": 3600}),
            response(200, {"user": {"username": "viewer"}}),
        ]
        device = self.client.device_code()
        self.assertEqual(device.qr_url, "https://trakt.tv/activate/ABCD1234")
        self.assertEqual(self.client.poll(device), Pending(5))
        self.assertEqual(self.client.poll(device), Pending(15))
        self.assertEqual(self.client.poll(device),
                         TraktAuth("access", "refresh", 1_800_003_600, "viewer"))
        calls = self.session.request.call_args_list
        self.assertEqual(calls[0].args, ("POST", API + "/oauth/device/code"))
        self.assertEqual(calls[0].kwargs["headers"]["trakt-api-version"], "2")
        self.assertEqual(calls[0].kwargs["headers"]["trakt-api-key"], "client-id")
        self.assertEqual(calls[1].kwargs["json"]["code"], "private")
        self.assertEqual(calls[-1].kwargs["headers"]["Authorization"], "Bearer access")
        with self.assertRaisesRegex(TraktError, "expired"):
            self.client.poll(replace(device, deadline=0))
        self.assertEqual(self.session.request.call_count, 5)

    def test_device_denied_and_unconfigured(self) -> None:
        self.session.request.side_effect = [
            response(200, {"device_code": "private", "user_code": "ABCD1234",
                           "verification_url": "https://trakt.tv/activate",
                           "interval": 5, "expires_in": 90}), response(418),
        ]
        device = self.client.device_code()
        with self.assertRaisesRegex(TraktError, "denied"):
            self.client.poll(device)
        empty = TraktClient("", "", self.session)
        self.assertFalse(empty.sync(self.profile))
        with self.assertRaisesRegex(TraktError, "not configured"):
            empty.device_code()
        self.assertEqual(self.session.request.call_count, 2)

    @patch("src.trakt.time", return_value=1_800_000_000)
    def test_refresh_before_expiry_and_on_unauthorized(self, _time: Mock) -> None:
        for expires, stale_rejected in [(1_800_000_030, False), (1_800_000_300, True)]:
            with self.subTest(stale_rejected=stale_rejected):
                self.authorize(expires)
                self.session.request.reset_mock()
                self.session.request.side_effect = [
                    *([response(401)] if stale_rejected else []),
                    response(200, {"access_token": "rotated", "refresh_token": "rotated-refresh",
                                   "created_at": 1_800_000_000, "expires_in": 3600}),
                    response(200, []),
                ]
                self.client.authenticated(self.profile, "GET", "/sync/playback")
                self.assertEqual(self.profile.get_trakt_auth(),
                                 TraktAuth("rotated", "rotated-refresh", 1_800_003_600, "viewer"))
                refresh, pull = self.session.request.call_args_list[-2:]
                self.assertEqual(refresh.args, ("POST", API + "/oauth/token"))
                self.assertEqual(refresh.kwargs["json"]["refresh_token"], "refresh")
                self.assertEqual(pull.kwargs["headers"]["Authorization"], "Bearer rotated")

    def test_sync_paginates_and_merges_newer_progress_per_title(self) -> None:
        self.authorize()
        self.profile.put_progress(Progress("movie", "tt01", "tt01", 15, 6000, False, OLD))
        self.profile.put_progress(Progress("series", "tt02", "tt02:1:3", 99, 100, True, NEW))
        self.session.request.side_effect = [
            response(200, [{"movie": MOVIE, "progress": 30, "paused_at": NEW},
                           {"show": SHOW, "episode": {"season": 1, "number": 2, "runtime": 30},
                            "progress": 50, "paused_at": NEW}]),
            response(200, [{"movie": {"ids": {"imdb": "tt03"}}, "last_watched_at": OLD}]),
            response(200, [{"show": SHOW, "seasons": [{"number": 1, "episodes": [
                {"number": 1, "last_watched_at": NEW},
                {"number": 3, "last_watched_at": OLD},
            ]}]}]),
            response(200, [{"movie": MOVIE}], **{"X-Pagination-Page-Count": "2"}),
            response(200, [{"show": SHOW}], **{"X-Pagination-Page-Count": "2"}),
        ]
        self.assertTrue(self.client.sync(self.profile))
        self.assertEqual([call.args[1].removeprefix(API) for call in self.session.request.call_args_list],
                         ["/sync/playback", "/sync/watched/movies", "/sync/watched/shows",
                          "/sync/watchlist", "/sync/watchlist"])
        self.assertEqual(self.session.request.call_args.kwargs["params"]["page"], 2)
        items = {(item.meta_id, item.video_id): item for item in list_progress(self.profile)}
        self.assertEqual(len(items), 5)
        self.assertEqual(items["tt01", ""].position_s, 1800)
        self.assertEqual(items["tt02", "tt02:1:2"].position_s, 900)
        self.assertTrue(items["tt03", ""].watched)
        self.assertTrue(items["tt02", "tt02:1:1"].watched)
        self.assertEqual(items["tt02", "tt02:1:3"].position_s, 99)
        self.assertEqual([meta["id"] for meta in cached_snapshot(self.profile)[1]], ["tt01", "tt02"])
        self.profile.set_trakt_auth(None)
        self.assertEqual(cached_snapshot(self.profile), ([], []))
        self.assertEqual(len(list_progress(self.profile)), 2)

    def test_discover_rows_cache_and_sign_in(self) -> None:
        self.session.request.side_effect = [
            response(200, [{"watchers": 9, "movie": MOVIE}, {"watchers": 3, "movie": MOVIE},
                           {"watchers": 1, "movie": {"title": "No id", "ids": {}}}]),
        ]
        items = self.client.discover(self.profile, "trakt-trending-movies", now=1000)
        self.assertEqual(items, [{"id": "tt01", "type": "movie", "name": "Movie"}])
        call = self.session.request.call_args
        self.assertEqual(call.args[1], API + "/movies/trending")
        self.assertNotIn("Authorization", call.kwargs["headers"])  # trending is public
        # Cached for six hours, then fetched again.
        self.assertEqual(self.client.discover(self.profile, "trakt-trending-movies",
                                              now=1000 + 3600), items)
        self.assertEqual(self.session.request.call_count, 1)
        # Recommendations need sign-in; without it nothing is requested.
        self.assertEqual(self.client.discover(self.profile, "trakt-recommended-series"), [])
        self.assertEqual(self.session.request.call_count, 1)
        self.authorize()
        self.session.request.side_effect = [response(200, [SHOW])]
        self.assertEqual(self.client.discover(self.profile, "trakt-recommended-series"),
                         [{"id": "tt02", "type": "series", "name": "Show"}])
        self.assertEqual(self.session.request.call_args.kwargs["headers"]["Authorization"],
                         "Bearer access")

    def test_people_related_and_credits(self) -> None:
        self.session.request.side_effect = [
            response(200, {"cast": [
                {"characters": ["Neo"], "person": {"name": "Keanu Reeves",
                                                   "ids": {"trakt": 1, "slug": "keanu-reeves"}}},
                {"characters": [], "person": {"name": "No ids", "ids": {}}}]}),
            response(200, [{"title": "Dark City", "year": 1998, "ids": {"imdb": "tt0118929"}}]),
            response(200, {"cast": [{"characters": ["Neo"], "movie": {
                "title": "The Matrix", "year": 1999, "ids": {"imdb": "tt0133093"}}},
                {"characters": ["John"], "movie": {
                    "title": "John Wick", "year": 2014, "ids": {"imdb": "tt2911666"}}}]}),
            response(200, {"cast": [{"characters": ["Host"], "show": {
                "title": "A Show", "year": 2005, "ids": {"imdb": "tt0000002"}}}]}),
        ]
        self.assertEqual(self.client.people("movie", "tt0133093"), [
            {"id": "keanu-reeves", "name": "Keanu Reeves", "character": "Neo"}])
        self.assertEqual(self.session.request.call_args.args[1], API + "/movies/tt0133093/people")
        self.assertEqual(self.client.related("series", "tt0133093"), [
            {"id": "tt0118929", "type": "series", "name": "Dark City", "releaseInfo": "1998"}])
        self.assertEqual(self.session.request.call_args.args[1], API + "/shows/tt0133093/related")
        credits = self.client.credits("keanu-reeves")
        self.assertEqual([meta["id"] for meta in credits], ["tt2911666", "tt0000002", "tt0133093"])
        self.assertEqual(credits[1]["type"], "series")
        # Answers are kept: asking again makes no request.
        self.client.people("movie", "tt0133093")
        self.assertEqual(self.session.request.call_count, 4)
        self.assertEqual(self.client.people("movie", "not-imdb"), [])
        self.assertEqual(self.client.credits("../x"), [])

    def test_new_on_digital_uses_last_30_days_most_voted(self) -> None:
        self.session.request.side_effect = [response(200, [
            {"released": "2026-11-10", "movie": {"title": "Small", "votes": 3,
                                                 "ids": {"imdb": "tt0000003"}}},
            {"released": "2026-11-12", "movie": {"title": "Big", "votes": 9000,
                                                 "ids": {"imdb": "tt0000004"}}}])]
        now = 1_795_000_000  # 2026-11-18 UTC
        items = self.client.discover(self.profile, "trakt-new-digital", now=now)
        self.assertEqual([item["name"] for item in items], ["Big", "Small"])
        call = self.session.request.call_args
        self.assertEqual(call.args[1], API + "/calendars/all/dvd/2026-10-19/31")
        self.assertEqual(call.kwargs["params"], {"extended": "full"})

    def test_failed_pull_keeps_previous_snapshot(self) -> None:
        self.authorize()
        self.profile.set_setting("trakt_snapshot", {"watchlist": [{"id": "tt01"}]})
        self.session.request.side_effect = [response(200, []), response(503)]
        with self.assertRaisesRegex(TraktError, "503"):
            self.client.sync(self.profile)
        self.assertEqual(cached_snapshot(self.profile)[1], [{"id": "tt01"}])

    def test_scrobbles_and_history_payloads(self) -> None:
        self.authorize()
        movie = Progress("movie", "tt01", "", 60, 100, False, NEW)
        episode = Progress("series", "tt02", "tt02:1:4", 100, 100, True, NEW)
        self.session.request.side_effect = [
            response(201, {}), response(201, {}), response(200, {"ids": {"trakt": 321}}),
            response(409), response(201, {"not_found": {"movies": []}}), response(201, {}),
        ]
        self.client.scrobble(self.profile, "start", movie)
        self.client.scrobble(self.profile, "pause", movie)
        self.client.scrobble(self.profile, "stop", episode)
        self.client.push_watched(self.profile, movie)
        self.client.push_watched(self.profile, episode)
        start, pause, lookup, stop, movie_mark, episode_mark = self.session.request.call_args_list
        self.assertEqual(start.args, ("POST", API + "/scrobble/start"))
        self.assertEqual(pause.args, ("POST", API + "/scrobble/pause"))
        self.assertEqual(pause.kwargs["json"]["progress"], 60)
        self.assertEqual(lookup.args, ("GET", API + "/shows/tt02/seasons/1/episodes/4"))
        self.assertEqual(stop.args, ("POST", API + "/scrobble/stop"))
        self.assertEqual(stop.kwargs["json"]["episode"], {"ids": {"trakt": 321}})
        self.assertEqual(stop.kwargs["json"]["progress"], 100)
        self.assertEqual(movie_mark.args, ("POST", API + "/sync/history"))
        self.assertEqual(movie_mark.kwargs["json"]["movies"][0]["watched_at"], NEW)
        season = episode_mark.kwargs["json"]["shows"][0]["seasons"][0]
        self.assertEqual(season["episodes"], [{"number": 4, "watched_at": NEW}])
