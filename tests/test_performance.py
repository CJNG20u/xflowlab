"""Bounded artwork, shared downloads, and indexed per-profile reads."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from src.db import Database
from src.images import ImageLoader


class PerformanceTests(unittest.TestCase):
    def test_artwork_download_is_shared_across_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            loader = ImageLoader(Path(directory))
            self.addCleanup(loader.finish_close)
            entered, follower_ready, finish = Event(), Event(), Event()

            def fetch(_url: str) -> bytes:
                entered.set()
                finish.wait(7)
                return b"image"

            original = loader.downloads

            class ObservableDownloads(dict):
                def get(self, key: object, default: object = None) -> object:
                    found = super().get(key, default)
                    if found is not None:
                        follower_ready.set()
                    return found

            loader.downloads = ObservableDownloads(original)
            loader._download = Mock(side_effect=fetch)
            loader._decode = Mock(side_effect=lambda data, w, h: (data, w, h))
            with ThreadPoolExecutor(max_workers=2) as workers:
                try:
                    poster = workers.submit(loader._load, "https://example/art", 200, 300, 0)
                    self.assertTrue(entered.wait(2))
                    tint = workers.submit(loader._load, "https://example/art", 24, 24, 0)
                    self.assertTrue(follower_ready.wait(2))
                    finish.set()
                    self.assertEqual(poster.result(), (b"image", 200, 300))
                    self.assertEqual(tint.result(), (b"image", 24, 24))
                finally:
                    finish.set()
            self.assertEqual(loader._download.call_count, 1)
            self.assertEqual(len(list(Path(directory).glob("*.img"))), 1)

    def test_artwork_cache_eviction_and_clear_reset_accounting(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            loader = ImageLoader(root)
            self.addCleanup(loader.finish_close)
            with patch("src.images.MAX_CACHE", 8):
                loader._save(root / "one.img", b"12345")
                loader._save(root / "two.img", b"abcde")
                self.assertEqual(loader.cache_bytes, 5)
                self.assertEqual(len(list(root.glob("*.img"))), 1)
                self.assertEqual(loader.clear(), 1)
                self.assertEqual(loader.cache_generation, 1)
                self.assertEqual(loader.cache_bytes, 0)

    def test_profile_progress_uses_ordering_index(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            db = Database(Path(directory) / "db.sqlite3")
            first, = db.initialize()
            profile = db.for_profile(first.id)
            profile.set_setting("appearance", {"theme": "Cinema"})
            self.assertEqual(profile.get_settings(("appearance", "missing")),
                             {"appearance": {"theme": "Cinema"}})
            with closing(sqlite3.connect(db.path)) as conn:
                query = ("EXPLAIN QUERY PLAN SELECT type, meta_id, video_id, position_s, "
                         "duration_s, watched, updated_at FROM progress WHERE profile_id = ? "
                         "ORDER BY updated_at DESC, type, meta_id, video_id")
                plan = conn.execute(query, (first.id,)).fetchall()
            self.assertTrue(any("progress_recent" in row[-1] for row in plan))
            self.assertFalse(any("TEMP B-TREE" in row[-1] for row in plan))
