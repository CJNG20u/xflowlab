"""Local filters and the per-catalog Stremio search page contract."""
from __future__ import annotations

import json
import unittest
from dataclasses import replace
from threading import Event
from unittest.mock import Mock

from src.addons import AddonClient, AddonError
from src.browse_filters import BrowseFilters, history, remember_query, suggestions
from src.db import Addon


class BrowseTests(unittest.TestCase):
    def test_local_filters_handle_unknown_year_rating_and_type(self) -> None:
        filters = BrowseFilters(1990, 1999, 7.5, "Science Fiction", "movie")
        meta = {"releaseInfo": "1999–2000", "imdbRating": "8.2",
                "genres": ["SCIENCE FICTION", "Action"]}
        self.assertTrue(filters.matches(meta, "movie"))
        self.assertFalse(filters.matches(meta, "series"))
        self.assertFalse(filters.matches({**meta, "year": 2000}, "movie"))
        self.assertFalse(filters.matches({**meta, "imdbRating": "NaN"}, "movie"))
        self.assertFalse(filters.matches({"imdbRating": "8.2"}, "movie"))
        self.assertEqual(BrowseFilters.load(filters.dump()), filters)
        self.assertEqual(BrowseFilters.load({"type_": [], "year_from": 2000, "year_to": 1999}),
                         BrowseFilters())

    def test_history_is_bounded_deduplicated_and_prefix_filtered(self) -> None:
        recent = remember_query(["Batman", "Star Trek", "Star Wars", ""], "STAR TREK")
        self.assertEqual(recent, ["STAR TREK", "Batman", "Star Wars"])
        self.assertEqual(suggestions(recent, "star"), ["STAR TREK", "Star Wars"])
        self.assertEqual(suggestions(recent, "batman"), [])
        self.assertEqual(len(history([str(n) for n in range(20)])), 12)

    def test_search_pages_send_skip_only_for_declared_catalogs(self) -> None:
        client = AddonClient()
        self.addCleanup(client.close)
        data = {
            "id": "sources", "name": "Sources", "version": "1",
            "resources": ["catalog"], "types": ["movie", "series"],
            "catalogs": [
                {"type": "movie", "id": "paged", "extra": [{"name": "search"}, {"name": "skip"}]},
                {"type": "movie", "id": "one", "extra": [{"name": "search"}]},
                {"type": "series", "id": "series", "extra": [{"name": "search"}]},
            ],
        }
        addon = Addon(1, "https://example.test/manifest.json", json.dumps(data), 0, True)
        client.catalog = Mock(return_value=[{"id": "tt1"}])
        cancel = Event()
        initial = list(client.search_pages([addon], "Title", cancel, type_="movie"))
        self.assertEqual({(item.catalog_id, item.paged) for item, _ in initial},
                         {("paged", True), ("one", False)})
        paged = next(item for item, _ in initial if item.paged)
        cursor = replace(paged, skip=1)
        client.catalog.side_effect = [AddonError("offline"), [{"id": "tt2"}]]
        first, = client.search_pages([], "Title", cancel, sources=[cursor])
        self.assertEqual(first[0], cursor)
        self.assertIsInstance(first[1], AddonError)
        retried, = client.search_pages([], "Title", cancel, sources=[cursor], refresh=True)
        self.assertEqual(retried, (cursor, [{"id": "tt2"}]))
        client.catalog.assert_called_with(addon.url, "movie", "paged",
                                          {"search": "Title", "skip": 1}, refresh=True)
        cancel.set()
        self.assertEqual(list(client.search_pages([], "Title", cancel, sources=[cursor])), [])
