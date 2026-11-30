import unittest
from unittest.mock import Mock

from src.music_actions import Listen, edit_playlist, scrobble, set_favorite
from src.music_library import MusicItem
from src.subsonic import MusicError, MusicServer


class MusicActionTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock(config=MusicServer.from_input("https://music.example", "owner", "secret"))
        self.account = {"user": {"username": "owner", "playlistRole": True}}
        self.playlist = MusicItem("playlist", "p", "Songs", owner="owner")
        self.song = MusicItem("song", "s", "Song")

    def test_playlist_mutation_checks_permission_and_track_index(self):
        playlist = {"playlist": {"owner": "owner", "entry": [{"id": "first"}, {"id": "s"}]}}
        self.client.call.side_effect = [self.account, playlist, {}]
        edit_playlist(self.client, "remove", self.playlist, track=self.song, index=1)
        self.client.call.assert_called_with(
            "updatePlaylist", {"playlistId": "p", "songIndexToRemove": 1}, retry=False)
        self.client.call.reset_mock()
        self.client.call.side_effect = [self.account, playlist]
        with self.assertRaisesRegex(MusicError, "playlist changed"):
            edit_playlist(self.client, "remove", self.playlist, track=self.song, index=0)
        self.assertEqual(self.client.call.call_count, 2)

    def test_create_favorite_and_scrobble_do_not_retry_writes(self):
        self.client.call.return_value = self.account
        edit_playlist(self.client, "create", name="My songs")
        self.client.call.assert_called_with("createPlaylist", {"name": "My songs"}, retry=False)
        set_favorite(self.client, MusicItem("artist", "a", "Artist"), False)
        self.client.call.assert_called_with("unstar", {"artistId": "a"}, retry=False)
        scrobble(self.client, self.song, submission=False)
        endpoint, params = self.client.call.call_args.args
        self.assertEqual((endpoint, params["id"], params["submission"]), ("scrobble", "s", "false"))
        self.assertFalse(self.client.call.call_args.kwargs["retry"])

    def test_reconnect_and_seek_cannot_duplicate_a_completed_listen(self):
        listen = Listen()
        listen.sample(0, 0)
        listen.sample(90, 1)  # seek
        self.assertFalse(listen.ready(100))
        listen.previous = None  # same listen after reconnect
        for stamp in range(81):
            listen.sample(stamp, stamp + 10)
        self.assertTrue(listen.ready(100))
        self.assertFalse(listen.ready(100))
