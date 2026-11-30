"""Artwork provider precedence, localized artwork and authenticated phone preferences."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlencode

import requests

from src.db import Database
from src.fanart import API, CACHE, FanartClient, extract
from src.metadata import MetadataError, MetadataPrefs, merge_providers
from src.metadata import extract as tmdb_extract
from src.phone_setup import parse_form

ROOT = "https://assets.fanart.tv/"
KEY = "test_fanart_key_0123"


class FanartTests(unittest.TestCase):
    def test_localized_assets_and_provider_fallback(self) -> None:
        data = {
            "hdtvlogo": [{"url": ROOT + "english.png", "lang": "en", "likes": "100"}],
            "clearlogo": [{"url": ROOT + "spanish.png", "lang": "es", "likes": "1"}],
            "showbackground": [{"url": ROOT + "wide.jpg", "lang": "00"}],
            "tvposter": [{"url": "https://example.org/untrusted.jpg", "lang": "es"}],
        }
        fanart = extract(data, "series", "es")
        self.assertEqual(fanart, {"logo": ROOT + "spanish.png", "background": ROOT + "wide.jpg"})
        addon = {"name": "Title", "poster": "addon", "logo": "addon"}
        tmdb = {"poster": "tmdb", "certification": "R"}
        self.assertEqual(merge_providers(addon, tmdb, fanart, "Fanart.tv first"),
                         {"name": "Title", "poster": "tmdb", "logo": ROOT + "spanish.png",
                          "background": ROOT + "wide.jpg", "certification": "R"})
        self.assertEqual(merge_providers(addon, tmdb, fanart, "Addon first")["poster"], "addon")
        self.assertEqual(merge_providers(addon, {}, {}, "Fanart.tv first"), addon)
        self.assertEqual(MetadataPrefs(artwork="Fanart.tv first").preferred_artwork, "Addon first")
        localized = tmdb_extract({"images": {"posters": [
            {"iso_639_1": "en", "file_path": "/english"},
            {"iso_639_1": "es", "file_path": "/spanish"},
        ]}}, "tv", "es")
        self.assertTrue(localized["poster"].endswith("/spanish"))

    def test_api_cache_failure_and_key_handling(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "cinema.db")
            profile = db.for_profile(db.initialize()[0].id)
            session = Mock(spec=requests.Session)
            ok = Mock(status_code=200)
            ok.json.return_value = {"tvposter": [{"url": ROOT + "poster.jpg", "lang": "en"}]}
            session.get.side_effect = [ok, requests.Timeout(KEY)]
            result = FanartClient(session).artwork(profile, KEY, "series", "tt01", "en")
            self.assertEqual(result, {"poster": ROOT + "poster.jpg"})
            self.assertEqual(FanartClient(session).artwork(profile, KEY, "series", "tt01", "en"),
                             result)
            session.get.assert_called_once_with(f"{API}/tv/tt01", params={"source": "imdb"},
                                                headers={"api-key": KEY}, timeout=6,
                                                allow_redirects=False)
            self.assertNotIn(KEY, str(profile.get_setting(CACHE)))
            with self.assertRaisesRegex(MetadataError, "^Could not reach Fanart.tv\\.$"):
                FanartClient(session).artwork(profile, KEY, "movie", "tt02", "en")

    def test_phone_submission_validates_and_masks_key(self) -> None:
        _, changes = parse_form(urlencode({"fanart": KEY, "artwork": "Fanart.tv first",
                                           "artwork_language": "es"}))
        self.assertFalse(changes.empty)
        self.assertEqual(changes.fanart_key, KEY)
        self.assertEqual(changes.artwork_priority, "Fanart.tv first")
        self.assertEqual(changes.artwork_language, "es")
        self.assertNotIn(KEY, repr(changes.summary()))
        with self.assertRaisesRegex(ValueError, "Unknown artwork"):
            parse_form("artwork_language=qw")
