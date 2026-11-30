"""Simkl client against mocked HTTP and a real profile database."""
from __future__ import annotations

from pathlib import Path
from time import time
from unittest.mock import Mock

import pytest
import requests

from src.db import Database, Progress
from src.simkl import (
    API, CACHE, SETTING, Account, SimklClient, SimklError, cached_progress, history_body,
    valid_client_id, watched_progress,
)
from src.trakt import cached_snapshot

CLIENT = "a" * 32


def response(status: int, body: object = None) -> Mock:
    result = Mock(spec=requests.Response)
    result.status_code = status
    result.ok = status < 400
    result.content = b"x" if body is not None else b""
    result.json.return_value = body
    return result


@pytest.fixture
def profile(tmp_path: Path):
    db = Database(tmp_path / "cinema.db")
    return db.for_profile(db.initialize()[0].id)


def test_account_and_client_id():
    assert valid_client_id(CLIENT) and not valid_client_id("short") \
        and not valid_client_id("x" * 20 + "!")
    assert Account.load({"client_id": "bad id"}) == Account()
    account = Account.load({"client_id": CLIENT, "access_token": "t", "expires_at": "5"})
    assert account.signed_in and account.expires_at == 5 and account.masked == "•••• aaaa"
    assert not Account(CLIENT).signed_in


def test_device_sign_in_flow():
    session = Mock(spec=requests.Session)
    client = SimklClient(session)
    session.post.side_effect = [
        response(200, {"device_code": "dc", "user_code": "BDWP-HQPK",
                       "verification_uri": "https://simkl.com/pin",
                       "verification_uri_complete": "https://simkl.com/pin/BDWP-HQPK",
                       "expires_in": 900, "interval": 5}),
        response(400, {"error": "authorization_pending"}),
        response(400, {"error": "slow_down"}),
        response(200, {"access_token": "at", "refresh_token": "simkl_rt_1",
                       "expires_in": 604800}),
    ]
    device = client.device_code(CLIENT)
    assert device.user_code == "BDWP-HQPK" and device.qr_url.endswith("BDWP-HQPK")
    url, = session.post.call_args.args
    assert url == API + "/oauth2/device"
    assert session.post.call_args.kwargs["data"] == {"client_id": CLIENT,
                                                     "scope": "media:read media:write"}
    assert client.poll(CLIENT, device) == 5
    assert client.poll(CLIENT, device) == 10  # slow_down adds 5 s
    account = client.poll(CLIENT, device)
    assert isinstance(account, Account) and account.access_token == "at"
    assert account.refresh_token == "simkl_rt_1" and account.expires_at > time() + 600000
    assert session.post.call_args.kwargs["data"]["grant_type"] == \
        "urn:ietf:params:oauth:grant-type:device_code"
    session.post.side_effect = [response(400, {"error": "expired_token"})]
    with pytest.raises(SimklError, match="expired"):
        client.poll(CLIENT, device)
    session.post.side_effect = [response(401, {"error": "invalid_client"})]
    with pytest.raises(SimklError, match="client ID"):
        client.device_code(CLIENT)


ITEMS = {
    "movies": [
        {"status": "completed", "last_watched_at": "2026-11-01T20:00:00Z",
         "movie": {"title": "Pulp Fiction", "ids": {"simkl": 1, "imdb": "tt0110912"}}},
        {"status": "plantowatch", "last_watched_at": None,
         "movie": {"ids": {"imdb": "tt0000001"}}},
    ],
    "shows": [{"status": "watching", "last_watched_at": "2026-11-02T00:00:00Z",
               "show": {"ids": {"simkl": 2090, "imdb": "tt1520211"}},
               "seasons": [{"number": 1, "episodes": [
                   {"number": 2, "watched_at": "2026-11-02T00:32:20Z"}, {"number": 3}]}]}],
    "anime": [{"show": {"ids": {"mal": 5}}, "seasons": []}],
}


def test_watched_progress_parsing():
    progress = watched_progress(ITEMS)
    assert [(p.type, p.meta_id, p.video_id, p.watched, p.updated_at) for p in progress] == [
        ("movie", "tt0110912", "", True, "2026-11-01T20:00:00Z"),
        ("series", "tt1520211", "tt1520211:1:2", True, "2026-11-02T00:32:20Z"),
        ("series", "tt1520211", "tt1520211:1:3", True, "2026-11-02T00:00:00Z"),
    ]


def test_sync_uses_activities_and_merges_into_snapshot(profile):
    session = Mock(spec=requests.Session)
    client = SimklClient(session)
    assert client.sync(profile) is False  # not signed in: no request
    assert session.request.call_count == 0
    profile.set_setting(SETTING, Account(CLIENT, "at", "rt", time() + 86400).dump())
    session.request.side_effect = [response(200, {"all": "2026-11-02T00:40:00Z"}),
                                   response(200, ITEMS),
                                   response(200, {"all": "2026-11-02T00:40:00Z"})]
    assert client.sync(profile) is True
    first, second = session.request.call_args_list
    assert first.args == ("GET", API + "/sync/activities")
    params = second.kwargs["params"]
    assert params["client_id"] == CLIENT and params["app-name"] == "xcinemalab"
    assert params["extended"] == "full" and "app-version" in params
    assert second.kwargs["headers"]["Authorization"] == "Bearer at"
    assert client.sync(profile) is False  # unchanged activities: no all-items call
    assert session.request.call_count == 3
    assert len(cached_progress(profile)) == 3
    remote, watchlist = cached_snapshot(profile)  # Trakt signed out: Simkl supplies both.
    assert len(remote) == 3
    assert watchlist == [{"id": "tt0000001", "type": "movie", "name": "tt0000001"}]
    profile.set_setting(SETTING, Account(CLIENT).dump())  # signed out
    assert cached_progress(profile) == [] and profile.get_setting(CACHE)


def test_refresh_when_expired_and_history_push(profile):
    session = Mock(spec=requests.Session)
    client = SimklClient(session)
    profile.set_setting(SETTING, Account(CLIENT, "old", "simkl_rt_1", time() - 5).dump())
    session.post.side_effect = [response(200, {"access_token": "new", "expires_in": 604800})]
    session.request.side_effect = [response(201, {"added": {"movies": 1}, "not_found": {
        "movies": [], "shows": [], "episodes": []}})]
    movie = Progress("movie", "tt0110912", "", 100, 100, True, "2026-11-29T20:00:00Z")
    assert client.push_watched(profile, movie) is True
    assert session.post.call_args.kwargs["data"] == {
        "client_id": CLIENT, "grant_type": "refresh_token", "refresh_token": "simkl_rt_1"}
    stored = Account.load(profile.get_setting(SETTING))
    assert stored.access_token == "new" and stored.refresh_token == "simkl_rt_1"
    call = session.request.call_args
    assert call.args == ("POST", API + "/sync/history")
    assert call.kwargs["json"] == {"movies": [{"ids": {"imdb": "tt0110912"},
                                               "watched_at": "2026-11-29T20:00:00Z"}]}
    assert call.kwargs["headers"]["Authorization"] == "Bearer new"


def test_history_body_episode_and_unknown_ids():
    episode = Progress("series", "tt02", "tt02:3:7", 0, 0, True, "")
    assert history_body(episode) == {"shows": [{"ids": {"imdb": "tt02"}, "seasons": [
        {"number": 3, "episodes": [{"number": 7}]}]}]}
    assert history_body(Progress("movie", "xcllocal:abc", "", 0, 0, True, "")) is None
