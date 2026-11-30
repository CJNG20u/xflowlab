import unittest
from unittest.mock import Mock

from src.music_library import MusicItem
from src.music_lyrics import fetch_lyrics, structured_lyrics
from src.subsonic import MusicError


class LyricsTests(unittest.TestCase):
    def test_synced_lines_use_server_timing_offset_and_gaps(self):
        result = structured_lyrics({"lyricsList": {"structuredLyrics": [
            {"synced": True, "offset": 50, "line": [{"start": 150, "end": 250, "value": "One"},
                                                    {"start": 450, "value": "Two"}]},
        ]}})
        self.assertEqual(result.current(0), "")
        self.assertEqual(result.current(.12), "One")
        self.assertEqual(result.current(.25), "")
        self.assertEqual(result.current(.52), "Two")

    def test_server_without_structured_lyrics_can_supply_plain_text(self):
        client = Mock()
        client.call.side_effect = [MusicError("unsupported"),
                                   {"lyrics": {"value": "First line\nSecond line"}}]
        lyrics = fetch_lyrics(client, MusicItem("song", "id", "Song", artist="Artist"))
        self.assertEqual(lyrics.text, "First line\nSecond line")
        self.assertFalse(lyrics.starts)
        self.assertEqual(client.call.call_args.args,
                         ("getLyrics", {"artist": "Artist", "title": "Song"}))
