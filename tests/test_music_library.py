"""Mocked API behavior and cover URL isolation."""
import unittest
from unittest.mock import Mock

from src.music_library import MusicItem, albums, details, search
from src.music_proxy import MusicProxy
from src.subsonic import MusicServer


class MusicLibraryTests(unittest.TestCase):
    def test_album_paging_and_mixed_search(self):
        client = Mock()
        client.call.side_effect = [
            {"albumList2": {"album": [{"id": "a", "name": "Album", "year": 1990}]}},
            {"searchResult3": {"artist": [{"id": "r", "name": "Artist"}],
                               "song": [{"id": "s", "title": "Song", "track": 2,
                                         "duration": 100, "starred": "2026-01-01"}]}},
        ]
        self.assertEqual(albums(client, "Recently played", 16)[0].year, 1990)
        self.assertEqual(client.call.call_args.args[1]["offset"], 16)
        results = search(client, "sample", 32)
        self.assertEqual([item.kind for item in results], ["artist", "song"])
        self.assertEqual(results[1].track, 2)
        self.assertTrue(results[1].starred)
        self.assertEqual(client.call.call_args.args[1]["songOffset"], 32)

    def test_playlist_content_and_artwork_profile_isolation(self):
        client = Mock()
        client.call.return_value = {"playlist": {"id": "p", "name": "Favorites",
                                                  "entry": [{"id": "s", "title": "Song"}]}}
        playlist, songs, _ = details(client, MusicItem("playlist", "p", "Favorites"))
        self.assertEqual(playlist.title, "Favorites")
        self.assertEqual(songs[0].title, "Song")
        proxy = MusicProxy()
        config = MusicServer.from_input("https://music.example", "owner", "secret-password")
        base = "http://127.0.0.1:8000/local"
        proxy.configure(1, config)
        first = proxy.url(base, "getCoverArt", "a")
        self.assertEqual(proxy.url(base, "getCoverArt", "a"), first)
        self.assertNotIn("music.example", first)
        self.assertNotIn("secret-password", first)
        proxy.configure(2, config)
        handler = Mock()
        proxy.serve(handler, first.rsplit("/", 1)[1])
        handler.send_error.assert_called_once_with(404)
        self.assertNotEqual(proxy.url(base, "getCoverArt", "a"), first)

    def test_stream_grant_requests_raw_bytes_and_forwards_range(self):
        from unittest.mock import MagicMock, patch

        proxy = MusicProxy()
        config = MusicServer.from_input("https://music.example/base", "owner", "password")
        proxy.configure(1, config)
        url = proxy.url("http://127.0.0.1/local", "stream", "track")
        handler = Mock()
        handler.headers = {"Range": "bytes=1-5"}
        response = MagicMock(status_code=206)
        response.__enter__.return_value = response
        response.headers = {"Content-Type": "audio/flac", "Content-Length": "5",
                            "Content-Range": "bytes 1-5/7"}
        response.iter_content.return_value = [b"audio"]
        with patch("src.music_proxy.SubsonicClient") as connection:
            client = connection.return_value.__enter__.return_value
            client.request.return_value = response
            proxy.serve(handler, url.rsplit("/", 1)[1])
            client.request.assert_called_once_with(
                "stream", {"id": "track", "format": "raw"},
                headers={"Accept-Encoding": "identity", "Range": "bytes=1-5"})
        handler.wfile.write.assert_called_once_with(b"audio")
        handler.send_response.assert_called_once_with(206)

    def test_cover_cache_identity_is_stable_and_audio_grants_are_revoked(self):
        proxy = MusicProxy()
        proxy.use_install_secret("this-install")
        config = MusicServer.from_input("https://music.example", "owner", "password")
        base = "http://127.0.0.1/local"
        proxy.configure(1, config)
        cover = proxy.url(base, "getCoverArt", "front")
        started = proxy.url(base, "stream", "song")
        proxy.configure(2, config)
        self.assertNotEqual(cover, proxy.url(base, "getCoverArt", "front"))
        proxy.configure(1, config)
        self.assertEqual(cover, proxy.url(base, "getCoverArt", "front"))
        self.assertNotEqual(started, proxy.url(base, "stream", "song"))
        handler = Mock()
        proxy.serve(handler, started.rsplit("/", 1)[1])
        handler.send_error.assert_called_once_with(404)
