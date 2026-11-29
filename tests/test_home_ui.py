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
    assert line == "Drama, Crime · 2h 12m · 2019 · ★ 8.1"
    assert hero.meta_line({"type": "movie", "genres": ["Drama"], "runtime": "142 min",
                           "releaseInfo": "1994", "imdbRating": "9.3"}, rating=False) == \
        "Movie · Drama · 2h 22m · 1994"
    assert hero.meta_line({"imdbRating": "0"}) == ""
    assert hero.runtime_text(45) == "45m" and hero.runtime_text("TBA") == "TBA"
    assert hero.logo_size(4.0, 430, 130) == (430, 108)   # wide logo: width-bound
    assert hero.logo_size(1.0, 430, 130) == (130, 130)   # square logo: height-bound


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


def test_layout_scale():
    from src import layout

    assert layout.scale_for(1920, 1080) == 1.0
    assert layout.scale_for(1280, 720) == pytest.approx(2 / 3)
    assert layout.scale_for(3840, 2160) == 2.0
    assert layout.scale_for(2560, 1080) == 1.0  # ultrawide: height-bound
    assert layout.scale_for(0) == 1.0
    size = layout.Layout(scale=2.0)
    assert size.px(size.poster_width) == 380 and size.px(0.2) == 1


def test_oled_black_and_nuvio_default():
    from src.theme import Appearance, themed_css

    assert Appearance().theme == "Nuvio"
    css = themed_css(Appearance())
    assert "@define-color background #000000" in css
    assert "@define-color panel #1D2226" in css and "@define-color group #232D30" in css
    cinema = Appearance.load({"theme": "Cinema"})
    assert "@define-color background #0B0B0B" in themed_css(cinema)
    assert "@define-color background #000000" in themed_css(Appearance.load({"theme": "Cinema",
                                                                             "oled": True}))
    # The retired tint can't be switched back on from old settings.
    assert Appearance.load({"dynamic_background": True}).dynamic_background is False


def test_row_titles():
    home = gtk_module("views.home")
    assert home.row_title({"id": "top", "type": "movie", "name": "Popular"}, "Cinemeta") == \
        "Popular - Movie"
    assert home.row_title({"id": "x", "type": "series", "name": "Trending Series"}, "TMDB") == \
        "Trending Series · TMDB"


def test_gradient_focus_outline():
    from src.theme import Appearance, focus_image, themed_css

    css = themed_css(Appearance())
    # Green → cyan → blue → purple, painted in the border box of focused controls.
    assert "linear-gradient(to right, #56E52C, #38D9DC, #5487FF, #913CFF)" in css
    assert "background-clip: padding-box, border-box" in css
    assert "outline: none" in css  # no GTK focus rectangles
    dim = focus_image(Appearance(), 0.6)
    assert "alpha(#56E52C, 0.6)" in dim and dim in css  # the open category's dimmer outline
    solid = Appearance.load({"focus_gradient": False, "accent": "#FFEE00"})
    assert "#56E52C" not in themed_css(solid)
    assert focus_image(solid) == "linear-gradient(@focus_ring, @focus_ring)"
    assert Appearance.load({}).focus_gradient is True
