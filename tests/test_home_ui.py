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


def test_trakt_list_row_retries_filters_and_ignores_stale_pages(monkeypatch):
    from unittest.mock import Mock

    gtk_module("window")
    from gi.repository import Gdk

    from src import parental
    from src.addons import AddonClient
    from src.views import home

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")

    key = "trakt-list:5"
    client = Mock()
    client.custom_lists.return_value = [(key, "Weekend · Trakt")]
    client.custom_list_items.side_effect = [
        ([{"id": "tt1", "type": "movie"}, {"id": "tt2", "type": "series"}], True),
        ([], True),
    ]
    ratings = {"tt1": "R", "tt2": "TV-Y"}
    monkeypatch.setattr(home, "find_meta", lambda _client, _addons, _type, id_:
                        {"certification": ratings[id_]})
    monkeypatch.setattr(parental, "current", parental.Lock(limit="7"))

    jobs = []
    view = home.HomeView(Mock(), AddonClient(), Mock(),
                         lambda job, done, fail: jobs.append((job, done, fail)),
                         Mock(), Mock(), trakt_client=client)
    _, populate, _ = jobs.pop(0)
    populate(([], [], [], RowLayout().toggled(key), False))
    job, done, _ = jobs.pop(0)
    done(job())
    row = view.custom_rows[0]
    _, _, fail = jobs.pop(0)
    fail("Offline")
    assert row.buttons[0].get_label() == "Retry"
    row.buttons[0].emit("clicked")
    job, done, _ = jobs.pop(0)
    done(job())
    assert [card.meta["id"] for card in row.buttons[:-1]] == ["tt2"]
    assert row.buttons[-1].get_label() == "Load more"

    row.buttons[-1].emit("clicked")
    job, done, _ = jobs.pop(0)
    result = job()
    view.clear_custom_lists()
    done(result)
    assert view.custom_rows == []
    assert row.box.get_parent() is None


def test_hero_drops_late_mdblist_ratings():
    from unittest.mock import Mock

    gtk_module("window")
    from gi.repository import Gdk

    from src.views.hero import Hero

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")

    replies = {}
    hero = Hero(Mock(), Mock(), fetch_ratings=lambda meta, done: replies.update({meta["id"]: done}))
    hero.show({"id": "tt1", "type": "movie"})
    hero.show({"id": "tt2", "type": "movie", "imdbRating": "8.5"})
    replies["tt1"]("Metacritic 73/100")
    assert not hero.extra_ratings.get_visible()
    replies["tt2"]("Letterboxd 4.1/5")
    assert hero.extra_ratings.get_visible()
    assert hero.extra_ratings.get_label() == "Letterboxd 4.1/5"
    assert hero.rating.get_label() == "8.5"


def test_hero_drops_late_provider_artwork():
    from unittest.mock import Mock

    gtk_module("window")
    from gi.repository import Gdk

    from src.views.hero import Hero

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")

    replies = {}
    backdrops = []
    hero = Hero(Mock(), backdrops.append,
                fetch_artwork=lambda meta, done: replies.update({meta["id"]: done}))
    hero.show({"id": "tt1", "type": "movie", "poster": "https://addon/one.jpg"})
    hero.show({"id": "tt2", "type": "movie", "background": "https://addon/two.jpg"})
    replies["tt1"]({"background": "https://fanart/old.jpg"})
    assert backdrops == ["https://addon/one.jpg", "https://addon/two.jpg"]
    replies["tt2"]({"background": "https://fanart/two.jpg", "logo": "https://fanart/two.png"})
    assert backdrops[-1] == "https://fanart/two.jpg"
    assert hero.logo_url == "https://fanart/two.png"


def test_library_collection_switch_ignores_old_results(tmp_path):
    from unittest.mock import Mock

    gtk_module("window")
    from gi.repository import Gdk

    from src.db import Database
    from src.views.library import LibraryView

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")

    db = Database(tmp_path / "cinema.db")
    profile = db.for_profile(db.initialize()[0].id)
    collection = profile.create_collection("Weekend")
    profile.put_library("movie", "tt1", '{"name":"Library title"}')
    profile.put_collection_item(collection.id, "series", "tt2", '{"name":"Collection title"}')
    jobs = []
    view = LibraryView(profile, Mock(), lambda job, done, fail: jobs.append((job, done, fail)),
                       Mock(), Mock(), Mock(), Mock(), Mock())
    view.load()
    read_library, loaded_library, _ = jobs.pop(0)
    view.select_collection(collection)
    read_collection, loaded_collection, _ = jobs.pop(0)
    loaded_collection(read_collection())
    loaded_library(read_library())
    assert view.heading.get_label() == "Weekend"
    assert view.manage in view.focus_rows()[0]
    assert [card.meta["id"] for card in view.cards] == ["tt2"]
    view.select_collection(None)
    read_library, loaded_library, _ = jobs.pop(0)
    loaded_library(read_library())
    assert [card.meta["id"] for card in view.cards] == ["tt1"]
    assert view.manage not in view.focus_rows()[0]


def test_discover_keeps_paging_after_locally_filtered_page():
    import json
    from unittest.mock import Mock

    gtk_module("window")
    from gi.repository import Gdk

    from src.browse_filters import BrowseFilters
    from src.views.discover import DiscoverView

    if Gdk.Display.get_default() is None:
        pytest.skip("GTK integration requires a display")

    manifest = {
        "id": "test", "name": "Test", "version": "1", "types": ["movie"],
        "resources": ["catalog"], "catalogs": [{"type": "movie", "id": "items",
            "extra": [{"name": "skip"}, {"name": "sort", "options": ["Popular"]}]}],
    }
    addon = Addon(1, "https://test/manifest.json", json.dumps(manifest), 0, True)
    jobs = []
    client = Mock()
    client.catalog.side_effect = [
        [{"id": "tt1", "year": 1999}], [{"id": "tt2", "year": 2001}],
        [{"id": "tt2", "year": 2001}],
    ]
    view = DiscoverView(Mock(), client, Mock(),
                        lambda job, done, fail: jobs.append((job, done, fail)),
                        Mock(), Mock(), Mock())
    view.sources_ready([addon], {
        "catalog": [addon.url, "movie", "items"], "sort": "Popular",
        "filters": BrowseFilters(year_from=2000).dump(),
    })
    jobs.pop(0)  # Remembered view write.
    job, loaded, _ = jobs.pop(0)
    loaded(job())
    assert view.cards == [] and view.more.get_visible()
    client.catalog.assert_called_with(addon.url, "movie", "items", {"sort": "Popular"})
    view.more.emit("clicked")
    job, loaded, _ = jobs.pop(0)
    loaded(job())
    assert [card.meta["id"] for card in view.cards] == ["tt2"]
    client.catalog.assert_called_with(addon.url, "movie", "items",
                                      {"sort": "Popular", "skip": 1})
    view.more.emit("clicked")
    job, loaded, _ = jobs.pop(0)
    loaded(job())
    assert not view.more.get_visible()


def test_restricted_progress_rows_wait_for_ratings_and_discard_obsolete_results(monkeypatch):
    from types import SimpleNamespace

    from src import parental

    home = gtk_module("views.home")
    monkeypatch.setattr(parental, "current", parental.Lock(limit="12", unrated="Block"))
    ratings = {"tt1": {"certification": "PG"}, "tt2": {"certification": "R"}, "tt3": {}}
    monkeypatch.setattr(home, "find_meta", lambda _client, _addons, _type, id_: ratings[id_])
    queued = []
    rendered = []
    view = SimpleNamespace(review_tickets={}, client=None,
                           submit=lambda job, done, fail: queued.append((job, done)))
    row = object()
    entries = [({"id": id_, "type": "movie"}, None) for id_ in ratings]
    def render(found, reviewed):
        rendered.append((found, reviewed))

    home.HomeView.review_row(view, [], row, entries, render)
    home.HomeView.review_row(view, [], row, entries, render)
    stale, fresh = queued
    assert not rendered
    stale[1](stale[0]())
    assert not rendered
    fresh[1](fresh[0]())
    assert rendered == [([({"id": "tt1", "type": "movie", "certification": "PG"}, None)], True)]
