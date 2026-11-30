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
