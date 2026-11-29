"""Pure logic behind the Home hero, row settings, Discover and background tint."""
import pytest

from src.db import Addon
from src.home_rows import CONTINUE, WATCHLIST, RowLayout, catalog_key
from src.theme import tinted_background


def gtk_module(name: str):
    """Modules that import GTK at load time; skipped where PyGObject is unavailable."""
    try:
        return __import__(f"src.{name}", fromlist=["*"])
    except (ImportError, ValueError) as error:
        pytest.skip(f"GTK unavailable: {error}")


def test_row_layout_order_and_visibility():
    keys = [CONTINUE, WATCHLIST, "a", "b"]
    layout = RowLayout.load({"order": ["b", CONTINUE, "gone"], "hidden": ["a", 3]})
    assert layout.arrange(keys) == ["b", CONTINUE, WATCHLIST, "a"]
    assert not layout.visible("a") and layout.visible("b")
    moved = layout.moved(keys, WATCHLIST, -1)
    assert moved.arrange(keys) == ["b", WATCHLIST, CONTINUE, "a"]
    assert layout.moved(keys, "b", -1) == layout
    shown = layout.toggled("a")
    assert shown.visible("a") and RowLayout.load(shown.dump()) == shown
    assert RowLayout.load("junk") == RowLayout()
    assert catalog_key("https://x/manifest.json", "movie", "top") == \
        "https://x/manifest.json|movie|top"


def test_tint_stays_dark():
    tint = tinted_background("#0B0E14", (255, 255, 255))
    red, green, blue = (int(tint[i:i + 2], 16) for i in (1, 3, 5))
    assert 0.2126 * red + 0.7152 * green + 0.0722 * blue <= 48.5
    assert tinted_background("#0B0E14", (0, 0, 0)).startswith("#")


def test_average_rgb():
    images = gtk_module("images")
    pixels = bytes([255, 0, 0, 0, 0, 0, 255, 0])  # two RGBA pixels: red, blue
    assert images.average_rgb(pixels, 2, 1, 8, 4) == (127.5, 0, 127.5)
    assert images.average_rgb(b"", 0, 0, 0, 3) is None


def test_hero_meta_line():
    hero = gtk_module("views.hero")
    line = hero.meta_line({"releaseInfo": "2019", "runtime": "132 min",
                           "genres": ["Drama", "Crime", "Thriller", "Mystery"], "imdbRating": "8.1"})
    assert line == "2019 · 132 min · Drama, Crime, Thriller · ★ 8.1"
    assert hero.meta_line({"imdbRating": "0"}) == ""


def test_discover_sources_and_extras():
    discover = gtk_module("views.discover")
    import json

    manifest = {
        "id": "x", "name": "Catalogs", "version": "1", "types": ["movie", "series"],
        "resources": ["catalog"],
        "catalogs": [
            {"type": "movie", "id": "top", "name": "Top",
             "extra": [{"name": "genre", "options": ["Drama", "Comedy"]}, {"name": "skip"}]},
            {"type": "series", "id": "bygenre",
             "extra": [{"name": "genre", "isRequired": True, "options": ["Anime"]}]},
            {"type": "movie", "id": "search", "extra": [{"name": "search", "isRequired": True}]},
            {"type": "movie", "id": "nogenres", "extra": [{"name": "genre", "isRequired": True}]},
        ],
    }
    addon = Addon(1, "https://x/manifest.json", json.dumps(manifest), 0, True)
    sources = discover.discover_sources([addon])
    assert [source.catalog["id"] for source in sources] == ["top", "bygenre"]
    top, by_genre = sources
    assert top.genres() == ["Drama", "Comedy"]
    assert discover.page_extras(top, "", 0) == {}
    assert discover.page_extras(top, "Drama", 40) == {"genre": "Drama", "skip": 40}
    assert discover.page_extras(by_genre, "", 20) == {"genre": "Anime"}
    disabled = Addon(2, addon.url, addon.manifest_json, 1, False)
    assert discover.discover_sources([disabled]) == []
