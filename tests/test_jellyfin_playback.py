"""Jellyfin playback negotiation and local title metadata with mocked transport."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from threading import Lock
from unittest.mock import Mock

import requests

from src.jellyfin_playback import DEVICE_PROFILE, SessionInfo, playback_url
from src.local_metadata import artwork, read_nfo, series_directory
from src.local_source import Config, JellyfinError, LocalSource, jellyfin_progress
from src.trakt import merge_progress

SERVER = "https://server.test/jf"
ACCOUNT = {"server": SERVER, "user": "Me", "user_id": "user", "token": "test_jf_token"}


def response(status: int, data: object = None) -> Mock:
    reply = Mock(spec=requests.Response, status_code=status, ok=200 <= status < 300)
    reply.json.return_value = data
    return reply


class JellyfinPlaybackTests(unittest.TestCase):
    def setUp(self) -> None:
        # These tests exercise the client and request payloads without running a server.
        self.source = object.__new__(LocalSource)
        self.source.config = lambda: Config(jellyfin=ACCOUNT)
        self.source.device_id = "device"
        self.source.version = "1.40"
        self.source.session = Mock(spec=requests.Session)
        self.source.lock = Lock()
        self.source.base = lambda: "http://127.0.0.1/hidden"

    def test_static_and_compatible_streams_from_playback_info(self) -> None:
        first = {"PlaySessionId": "play", "MediaSources": [
            {"Id": "media", "SupportsDirectPlay": True, "SupportsTranscoding": True},
        ]}
        another = {"PlaySessionId": "alternate", "MediaSources": [
            {"Id": "media", "SupportsTranscoding": True,
             "TranscodingUrl": "/Videos/movie/master.m3u8?api_key=secret&MaxWidth=1920"},
        ]}
        self.source.session.post.side_effect = [response(200, first), response(200, another)]
        direct, compatible = self.source.jf_streams("movie", "xcljf:movie")
        self.assertIn("/jf/Videos/movie/stream?static=true&", direct["url"])
        self.assertEqual(compatible["url"], SERVER + "/Videos/movie/master.m3u8?MaxWidth=1920")
        self.assertNotIn("secret", compatible["url"])
        session = SessionInfo.parse(compatible["behaviorHints"]["xcinemaJellyfin"])
        self.assertEqual(session, SessionInfo("movie", "media", "alternate", "Transcode"))
        first_call, alternate_call = self.source.session.post.call_args_list
        self.assertTrue(first_call.kwargs["json"]["EnableDirectPlay"])
        self.assertEqual(first_call.kwargs["json"]["DeviceProfile"], DEVICE_PROFILE)
        self.assertFalse(alternate_call.kwargs["json"]["AllowVideoStreamCopy"])
        self.assertFalse(first_call.kwargs["allow_redirects"])

    def test_direct_stream_report_and_legacy_fallback(self) -> None:
        info = {"PlaySessionId": "play", "MediaSources": [
            {"Id": "media", "SupportsDirectStream": True,
             "TranscodingUrl": "/Videos/movie/master.m3u8?AllowVideoStreamCopy=true"},
        ]}
        self.source.session.post.side_effect = [response(200, info), response(204), response(404)]
        remux, = self.source.jf_streams("movie", "xcljf:movie")
        session = SessionInfo.parse(remux["behaviorHints"]["xcinemaJellyfin"])
        self.assertEqual(session.method, "DirectStream")
        self.source.report("progress", "movie", "xcljf:movie", 12.5,
                           account=ACCOUNT, session=session)
        url, = self.source.session.post.call_args.args
        self.assertTrue(url.endswith("/Sessions/Playing/Progress"))
        self.assertEqual(self.source.session.post.call_args.kwargs["json"], {
            "ItemId": "movie", "MediaSourceId": "media", "PlaySessionId": "play",
            "CanSeek": True, "PositionTicks": 125_000_000, "PlayMethod": "DirectStream",
            "IsPaused": False,
        })
        older, = self.source.jf_streams("movie", "xcljf:movie")
        self.assertTrue(older["url"].endswith("static=true"))

    def test_playback_urls_reject_foreign_origins_and_traversal(self) -> None:
        self.assertEqual(playback_url(SERVER, "movie", "https://other.test/Videos/movie/a"), "")
        self.assertEqual(playback_url(SERVER, "movie", "/Videos/movie/../other/a"), "")
        self.assertEqual(playback_url(SERVER, "movie", "/Videos/wrong/master.m3u8"), "")
        self.source.session.post.side_effect = requests.Timeout(ACCOUNT["token"])
        with self.assertRaisesRegex(JellyfinError, "^Couldn't negotiate playback with Jellyfin"):
            self.source.jf_streams("movie", "xcljf:movie")

    def test_jellyfin_resume_and_subtitles_keep_local_ids_and_header_auth(self) -> None:
        meta = {"type": "movie", "id": "xcljf:movie", "jellyfinProgress": {
            "position": 300_000_000, "duration": 800_000_000, "watched": False,
            "updated": "2026-01-01T01:00:00Z",
        }}
        resumed, = jellyfin_progress(meta)
        self.assertEqual((resumed.meta_id, resumed.video_id, resumed.position_s),
                         ("xcljf:movie", "", 30))
        old = resumed.__class__("movie", "xcljf:movie", "", 10, 80, False,
                                "2026-01-01T00:00:00Z")
        self.assertEqual(merge_progress([old], [resumed]), [resumed])
        self.source.jf = Mock(return_value={"MediaSources": [{"Id": "media", "MediaStreams": [
            {"Type": "Subtitle", "Index": 2, "Codec": "ass", "Language": "eng",
             "IsForced": True},
        ]}]})
        subtitle, = self.source.jf_subtitles("movie", "xcljf:movie")
        self.assertTrue(subtitle["url"].endswith("/movie/media/2.ass"))
        self.assertNotIn(ACCOUNT["token"], subtitle["url"])


class LocalMetadataTests(unittest.TestCase):
    def test_movie_sidecar_and_series_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            nfo = directory / "movie.nfo"
            nfo.write_text("<movie><title>Local</title><year>2007</year>"
                           "<uniqueid type='imdb'>tt123</uniqueid></movie>")
            poster = directory / "poster.jpg"
            poster.touch()
            def allowed(name: str) -> bool:
                return Path(name).is_relative_to(directory)
            self.assertEqual(read_nfo([nfo], "movie", allowed), {
                "name": "Local", "releaseInfo": "2007", "imdb_id": "tt123"})
            self.assertEqual(artwork(directory, "Local", True, allowed), {"poster": poster})
            self.assertEqual(series_directory(directory / "Season 01" / "S01E01.mp4"), directory)
            self.assertEqual(artwork(directory, "Local", True, lambda _: False), {})
