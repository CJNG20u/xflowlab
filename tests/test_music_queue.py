import unittest

from src.music_library import MusicItem
from src.music_queue import MusicQueue


def song(index):
    return MusicItem("song", str(index), f"Track {index}", duration=60)


class MusicQueueTests(unittest.TestCase):
    def test_edits_and_resume_preserve_current_identity(self):
        queue = MusicQueue()
        queue.replace([song(1), song(2), song(3)])
        self.assertTrue(queue.advance(1))
        queue.position = 22.5
        queue.move(1, 1)
        self.assertEqual(queue.current, song(2))
        queue.remove(1)
        self.assertEqual(queue.current, song(2))
        self.assertEqual(queue.position, 22.5)
        queue.add(song(4), next_=True)
        self.assertEqual(queue.tracks[queue.index + 1], song(4))
        stored = queue.dump("first")
        self.assertEqual(MusicQueue.load(stored, "first"), queue)
        self.assertIsNone(MusicQueue.load(stored, "second").current)

    def test_repeat_boundaries_and_shuffle(self):
        queue = MusicQueue()
        queue.replace([song(1), song(2), song(3)])
        queue.position = 20
        queue.toggle_shuffle()
        self.assertEqual(queue.current, song(1))
        self.assertCountEqual(queue.tracks, [song(1), song(2), song(3)])
        queue.repeat = "One"
        self.assertTrue(queue.advance(1, automatic=True))
        self.assertEqual(queue.current, song(1))
        self.assertEqual(queue.position, 0)
        self.assertTrue(queue.advance(1))
        queue.index = 2
        self.assertFalse(queue.advance(1, automatic=False))
        queue.repeat = "All"
        self.assertTrue(queue.advance(1))
        self.assertEqual(queue.index, 0)

    def test_video_waits_for_the_audio_stop_acknowledgement(self):
        from types import SimpleNamespace
        from unittest.mock import Mock

        from src.controllers.music_playback import MusicPlaybackController

        fake = SimpleNamespace(music_generation=5, music_active=True, music_loading=False,
                               music_stopping=False, closed=False, persist_music_queue=Mock(),
                               update_music_bar=Mock(), music_player=SimpleNamespace(stop=Mock()),
                               complete_music_listen=Mock())
        video = Mock()
        MusicPlaybackController.stop_music(fake, video)
        self.assertTrue(fake.music_stopping)
        video.assert_not_called()
        epoch, finish = fake.music_player.stop.call_args.args
        self.assertEqual(epoch, 6)
        finish()
        video.assert_called_once()
        self.assertFalse(fake.music_active or fake.music_stopping)
