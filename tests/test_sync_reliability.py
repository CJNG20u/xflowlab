"""History retry, duplicate prevention, account changes and imported Simkl state."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from time import time
from unittest.mock import Mock, patch

import requests

from src import simkl, sync_queue
from src.db import Database, Progress, TraktAuth
from src.trakt import CACHE, TraktClient, cached_snapshot

CLIENT = "a" * 32
ITEM = Progress("movie", "tt1", "", 60, 60, True, "2026-01-01T00:00:00Z")
UNWATCHED = Progress("movie", "tt1", "", 0, 0, False, "2026-01-02T00:00:00Z")


def response(status: int, data: object = None) -> Mock:
    result = Mock(spec=requests.Response, status_code=status, ok=status < 400,
                  content=b"{}" if data is not None else b"")
    result.json.return_value = data
    return result


class SyncReliabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Database(Path(tmp.name) / "cinema.db")
        self.profile = self.db.for_profile(self.db.initialize()[0].id)

    def test_trakt_immediate_ack_avoids_repeated_manual_watched_mark(self) -> None:
        session = Mock(spec=requests.Session)
        session.request.return_value = response(201, {"added": {"movies": 1}})
        client = TraktClient("id", "secret", session)
        self.profile.set_trakt_auth(TraktAuth("at", "rt", int(time()) + 600, "owner"))
        self.assertEqual(client.queue_history(self.profile, ITEM), (1, 0))
        self.assertEqual(client.queue_history(self.profile, ITEM), (0, 0))
        self.assertEqual(session.request.call_count, 1)
        self.profile.clear_trakt((CACHE, sync_queue.QUEUE_SETTING))
        self.assertIsNone(self.profile.get_trakt_auth())
        self.assertEqual(cached_snapshot(self.profile), ([], []))

    def test_simkl_replaces_offline_marks_and_removes_from_history(self) -> None:
        session = Mock(spec=requests.Session)
        client = simkl.SimklClient(session)
        account = simkl.Account(CLIENT, "at", "rt", time() + 600, "first")
        simkl.save_account(self.profile, account)
        session.request.side_effect = [requests.Timeout(), requests.Timeout(), response(201, {})]
        with patch.object(sync_queue, "time", return_value=1000):
            self.assertEqual(client.queue_history(self.profile, ITEM), (0, 1))
            self.assertEqual(client.queue_history(self.profile, UNWATCHED), (0, 1))
        with patch.object(sync_queue, "time", return_value=1020):
            self.assertEqual(client.flush(self.profile, scope=simkl.account_scope(account)), (0, 1))
        with patch.object(sync_queue, "time", return_value=1100):
            self.assertEqual(client.flush(self.profile, scope=simkl.account_scope(account)), (1, 0))
        self.assertTrue(session.request.call_args.args[1].endswith("/sync/history/remove"))
        self.assertEqual(session.request.call_args.kwargs["json"], {"movies": [{"ids": {"imdb": "tt1"}}]})
        self.profile.set_setting(simkl.QUEUE, sync_queue.add([], "watched", ITEM))
        simkl.save_account(self.profile, simkl.Account(CLIENT))
        self.assertEqual(self.profile.get_setting(simkl.QUEUE), [])
        self.assertEqual(cached_snapshot(self.profile), ([], []))

    def test_simkl_refresh_cannot_restore_signed_out_account(self) -> None:
        client = simkl.SimklClient(Mock(spec=requests.Session))
        account = simkl.Account(CLIENT, "at", "rt", time() - 600, "first")
        simkl.save_account(self.profile, account)

        def sign_out(*args: object, **kwargs: object) -> Mock:
            simkl.save_account(self.profile, simkl.Account(CLIENT))
            return response(200, {"access_token": "late", "expires_in": 60})

        client.session.post.side_effect = sign_out
        with self.assertRaisesRegex(simkl.SimklError, "account changed"):
            client.call(self.profile, "GET", "/sync/activities")
        self.assertFalse(simkl.Account.load(self.profile.get_setting(simkl.SETTING)).signed_in)

    def test_simkl_acknowledgement_and_newer_remote_mark_prevent_duplicate_upload(self) -> None:
        session = Mock(spec=requests.Session)
        session.request.return_value = response(201, {})
        client = simkl.SimklClient(session)
        account = simkl.Account(CLIENT, "at", "rt", time() + 600, "first")
        simkl.save_account(self.profile, account)
        self.assertEqual(client.queue_history(self.profile, ITEM), (1, 0))
        self.assertEqual(client.queue_history(self.profile, ITEM), (0, 0))
        self.assertEqual(session.request.call_count, 1)
        self.profile.set_setting(simkl.QUEUE, sync_queue.add([], "unwatched", UNWATCHED))
        self.profile.set_setting(simkl.CACHE, {"progress": [
            {**sync_queue.record_delivery({}, ITEM)["progress"][0],
             "updated_at": "2026-01-03T00:00:00Z"}]})
        self.assertEqual(client.flush(self.profile, scope=simkl.account_scope(account)), (1, 0))
        self.assertEqual(session.request.call_count, 1)

    def test_trakt_scrobble_prevents_manual_duplicate_and_respects_local_threshold(self) -> None:
        session = Mock(spec=requests.Session)
        session.request.return_value = response(201, {"action": "scrobble"})
        client = TraktClient("id", "secret", session)
        self.profile.set_trakt_auth(TraktAuth("at", "rt", int(time()) + 600, "owner"))
        client.scrobble(self.profile, "stop", ITEM)
        self.assertEqual(client.queue_history(self.profile, ITEM), (0, 0))
        self.assertEqual(session.request.call_count, 1)
        from dataclasses import replace
        client.scrobble(self.profile, "stop", replace(ITEM, position_s=50, watched=False))
        self.assertTrue(session.request.call_args.args[1].endswith("/scrobble/pause"))

    def test_trakt_watchlist_writes_update_only_the_initiating_profile(self) -> None:
        session = Mock(spec=requests.Session)
        session.request.side_effect = [response(201, {"added": {"movies": 1}}),
                                       response(200, {"deleted": {"movies": 1}})]
        client = TraktClient("id", "secret", session)
        self.profile.set_trakt_auth(TraktAuth("at", "rt", int(time()) + 600, "owner"))
        other = self.db.for_profile(self.db.add_profile("Other").id)
        title = {"id": "tt1", "name": "Movie", "type": "movie"}
        client.change_watchlist(self.profile, title, add=True)
        self.assertTrue(client.on_watchlist(self.profile, "movie", "tt1"))
        self.assertFalse(client.on_watchlist(other, "movie", "tt1"))
        client.change_watchlist(self.profile, title, add=False)
        self.assertFalse(client.on_watchlist(self.profile, "movie", "tt1"))
        self.assertTrue(session.request.call_args_list[0].args[1].endswith("/sync/watchlist"))
        self.assertTrue(session.request.call_args_list[1].args[1].endswith("/sync/watchlist/remove"))

    def test_simkl_imports_watchlist_and_resume_without_reposting(self) -> None:
        session = Mock(spec=requests.Session)
        client = simkl.SimklClient(session)
        simkl.save_account(self.profile, simkl.Account(CLIENT, "at", "rt", time() + 600, "first"))
        session.request.side_effect = [
            response(200, {"all": "now"}),
            response(200, {"movies": [{"status": "plantowatch", "movie": {
                "title": "Later", "ids": {"imdb": "tt2"}}}]}),
            response(200, [{"paused_at": ITEM.updated_at, "progress": 50,
                            "movie": {"ids": {"imdb": "tt1"}, "runtime": 100}}]),
        ]
        self.assertTrue(client.sync(self.profile, resume=True))
        progress, watchlist = cached_snapshot(self.profile)
        self.assertEqual((progress[0].position_s, progress[0].duration_s), (3000, 6000))
        self.assertEqual(watchlist, [{"name": "Later", "id": "tt2", "type": "movie"}])
        self.assertTrue(all(call.args[0] == "GET" for call in session.request.call_args_list))
