"""Collection migrations, membership isolation and existing library state."""
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from src.db import MIGRATIONS, Database, Progress
from src.home_rows import RowLayout, collection_row_key
from src.library_logic import collection_view_key, library_meta, load_view, sort_items


class CollectionTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Database(Path(temp.name) / "media.sqlite3")

    def test_upgrade_and_restore_legacy_library_and_progress(self) -> None:
        with closing(sqlite3.connect(self.db.path)) as conn, conn:
            for sql in MIGRATIONS[0]:
                conn.execute(sql)
            conn.execute("PRAGMA user_version = 1")
            conn.execute("INSERT INTO profiles (id, name, color) VALUES (1, 'Old', 'blue')")
            conn.execute("INSERT INTO library (profile_id, type, meta_id, meta_json) "
                         "VALUES (1, 'movie', 'tt1', '{}')")
            conn.execute("INSERT INTO progress (profile_id, type, meta_id, position_s, "
                         "duration_s, watched) VALUES (1, 'movie', 'tt1', 120, 120, 1)")
        legacy = self.db.backup()
        profile = self.db.for_profile(self.db.initialize()[0].id)
        self.assertEqual(profile.list_library()[0].meta_id, "tt1")
        self.assertTrue(profile.list_progress()[0].watched)
        self.assertEqual([(c.name, c.favorite) for c in profile.list_collections()],
                         [("Favorites", True)])
        profile.create_collection("New after backup")
        restored = self.db.for_profile(self.db.restore(legacy)[0].id)
        self.assertEqual(restored.list_library()[0].meta_id, "tt1")
        self.assertEqual([c.name for c in restored.list_collections()], ["Favorites"])

    def test_membership_isolation_and_delete_preserve_library(self) -> None:
        profile = self.db.for_profile(self.db.initialize()[0].id)
        other = self.db.for_profile(self.db.add_profile("Other").id)
        favorites = profile.list_collections()[0]
        collection = profile.create_collection("Weekend")
        self.assertEqual(other.create_collection("Weekend").name, "Weekend")
        with self.assertRaisesRegex(ValueError, "already exists"):
            profile.create_collection("weekend")
        with self.assertRaisesRegex(ValueError, "reserved"):
            profile.create_collection("Favorites")
        profile.put_library("movie", "tt1", "{}")
        profile.put_progress(Progress("movie", "tt1", "", 120, 120, True, "2026-01-01"))
        for item in (favorites, collection):
            profile.put_collection_item(item.id, "movie", "tt1", '{"name":"A"}')
            profile.put_collection_item(item.id, "movie", "tt1", '{"name":"B"}')
        self.assertEqual(profile.title_collections("movie", "tt1"), {favorites.id, collection.id})
        self.assertEqual(library_meta(profile.list_collection_items(collection.id)[0])["name"], "B")
        self.assertEqual(other.list_collection_items(collection.id), [])
        self.assertEqual(other.title_collections("movie", "tt1"), set())
        with self.assertRaisesRegex(ValueError, "Could not add"):
            other.put_collection_item(collection.id, "movie", "tt1", "{}")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            other.delete_collection(collection.id)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            profile.delete_collection(favorites.id)
        renamed = profile.rename_collection(collection.id, "After dinner")
        self.assertEqual(renamed.id, collection.id)
        profile.delete_collection(collection.id)
        self.assertEqual(profile.title_collections("movie", "tt1"), {favorites.id})
        profile.delete_collection_item(favorites.id, "movie", "tt1")
        self.assertEqual(profile.title_collections("movie", "tt1"), set())
        self.assertEqual(profile.list_library()[0].meta_id, "tt1")
        self.assertTrue(profile.list_progress()[0].watched)

    def test_row_visibility_and_sort_preferences(self) -> None:
        profile = self.db.for_profile(self.db.initialize()[0].id)
        collection = profile.create_collection("Weekend")
        key = collection_row_key(collection.id, collection.favorite)
        self.assertFalse(RowLayout().visible(key))
        self.assertTrue(RowLayout.load(RowLayout().toggled(key).dump()).visible(key))
        profile.set_setting(collection_view_key(collection.id), {"sort": "Title"})
        _, sort = load_view(profile.get_setting(collection_view_key(collection.id)))
        items = sort_items([{"name": "Z"}, {"name": "A"}], sort, {})
        self.assertEqual([item["name"] for item in items], ["A", "Z"])
