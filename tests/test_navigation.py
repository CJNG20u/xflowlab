import pytest

from src.navigation import Back, BackPolicy, next_index


def test_back_priority():
    policy = BackPolicy()
    assert policy.decide(0, overlay=True, playing=True, depth=2) == Back.CLOSE_OVERLAY
    assert policy.decide(0, overlay=False, playing=True, depth=2) == Back.STOP_PLAYER
    assert policy.decide(0, overlay=False, playing=False, depth=2) == Back.POP
    assert policy.decide(0, overlay=False, playing=False, depth=2, root=True) == Back.HOME
    assert policy.decide(0, overlay=False, playing=False, depth=1, scrolled_home=True) == Back.TOP
    assert policy.decide(0, overlay=False, playing=False, depth=1) == Back.PROMPT
    assert policy.decide(2, overlay=False, playing=False, depth=1) == Back.EXIT


def test_timeout_and_reset():
    policy = BackPolicy()
    for now in (0, 2.01):
        assert policy.decide(now, overlay=False, playing=False, depth=1) == Back.PROMPT
    policy.reset()
    assert policy.decide(3, overlay=False, playing=False, depth=1) == Back.PROMPT


@pytest.mark.parametrize("index,direction,count,expected", [
    (0, "up", 6, 0),
    (4, "down", 6, 5),
    (5, "down", 6, 5),
    (0, "right", 3, 1),
    (2, "right", 3, 2),
])
def test_focus(index: int, direction: str, count: int, expected: int) -> None:
    assert next_index(index, direction, count) == expected


def test_appearance() -> None:
    from src.theme import THEMES, Appearance, themed_css

    assert list(THEMES) == ["Cinema", "Cobalt", "Emerald", "Sunset", "Mono"]
    assert "scale(1.02)" in themed_css(Appearance())
    appearance = Appearance.load({"theme": "Emerald", "accent": "ffee00", "reduce_motion": True})
    css = themed_css(appearance)
    assert "@define-color accent #FFEE00" in css
    assert "transform:" not in css
    assert Appearance.load({"theme": [], "accent": "#xyzxyz"}) == Appearance()


def test_window(tmp_path, monkeypatch):
    import os
    import time
    if not os.environ.get("DISPLAY"):
        pytest.skip("GTK integration requires Xvfb")
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib
    from src.addons import AddonClient
    from src.db import Database, Progress
    from src.window import CinemaWindow
    from src.remote_input import Action, iter_popovers

    app = Adw.Application(application_id="io.github.cjng20u.xcinemalab.test")
    app.register()
    db = Database(tmp_path / "test.db")
    def catalog_manifest(_client, _url):
        return {
            "id": "test.addon", "name": "Cinemeta", "version": "1", "types": ["movie", "series"],
            "resources": ["catalog", "meta"],
            "catalogs": [
                {"type": "movie", "id": "movies"},
                {"type": "movie", "id": "search",
                 "extra": [{"name": "search", "isRequired": True}]},
            ],
        }

    fetched_catalogs = []

    def catalog(_client, _url, _type, catalog_id, *, refresh=False):
        fetched_catalogs.append(catalog_id)
        return [{"id": "tt01", "name": "Movie 1"}, {"id": "tt02", "name": "Movie 2"}]

    def meta(_client, _url, _resource, type_, item_id, extras=None, *, refresh=False):
        return {
            "id": item_id, "type": type_, "name": "Series" if type_ == "series" else "Movie",
            "videos": [
                {"id": "tt03:1:1", "season": 1, "episode": 1, "title": "Pilot"},
                {"id": "tt03:2:1", "season": 2, "episode": 1, "title": "Premiere"},
            ] if type_ == "series" else [],
        }

    monkeypatch.setattr(AddonClient, "fetch_manifest", catalog_manifest)
    monkeypatch.setattr(AddonClient, "catalog", catalog)
    monkeypatch.setattr(AddonClient, "_resource", meta)
    profile = db.for_profile(db.initialize()[0].id)
    profile.put_progress(Progress("series", "tt03", "tt03:2:1", 30, 100, False, "2026-11-29"))
    profile.put_progress(Progress("series", "tt03", "tt03:1:1", 100, 100, True, "2026-11-28"))
    window = CinemaWindow(app, enable_cec=False, database=db)
    window.present()
    context = GLib.MainContext.default()

    def wait_for(condition):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            if condition():
                return
            time.sleep(0.01)
        pytest.fail("Window did not reach expected state")

    def wait_for_idle():
        timeout = time.monotonic() + 5
        while window.busy and time.monotonic() < timeout:
            context.iteration(False)
            time.sleep(0.01)
        assert not window.busy
        while context.pending():
            context.iteration(False)

    wait_for_idle()
    # Two posters, then the "See All" card at the end of the catalog row.
    wait_for(lambda: len(window.home.focus_rows()) == 2 and
             len(window.home.focus_rows()[1]) == 3)
    resume_row, movies = window.home.focus_rows()
    assert fetched_catalogs == ["movies"]
    assert window.home.continue_row.box.get_first_child().get_label() == "Continue Watching"
    assert [name for name, button in window.rail.buttons.items() if button.get_visible()] == \
        ["Home", "Search", "Library", "Settings"]
    assert window.rail.buttons["Home"].has_css_class("active")
    resume_row[0].grab_focus()
    assert window.rail.expanded is False
    window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == window.rail.buttons["Home"]
    assert window.rail.expanded is True
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == window.rail.buttons["Search"]
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == resume_row[0]
    assert window.rail.expanded is False

    # Rows remember their last card: go right in the catalog row, up, then back down.
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == movies[0]
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == movies[1]
    wait_for(lambda: window.home.hero.current == "movie:tt02")  # hero follows focus
    window.handle_action(Action.DPAD_UP)
    assert window.get_focus() == resume_row[0]
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == movies[1]
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.DPAD_RIGHT)  # stays on the last card ("See All")
    assert window.get_focus() == movies[2]
    window.handle_action(Action.OK_SHORT)
    assert window.section() == "Discover"
    wait_for(lambda: window.discover.source is not None
             and window.discover.source.catalog["id"] == "movies")
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    movies[0].grab_focus()
    resume_row[0].grab_focus()

    window.open_section("Discover")
    assert window.section() == "Discover"
    assert window.rail.buttons["Discover"].has_css_class("active")
    wait_for(lambda: len(window.discover.cards) == 2)
    assert window.discover.catalog_buttons[0].get_label().startswith("movies · Movies")
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    resume_row[0].grab_focus()
    window.handle_action(Action.OK_SHORT)
    assert not window.rail.get_visible()
    wait_for(lambda: window.details.play_button.get_label() == "Resume")
    episode_summary = window.details.episode_buttons[0].get_child().get_last_child()
    assert episode_summary.get_last_child().get_fraction() == 0.3
    window.details.season_buttons[1].emit("clicked")
    episode_label = window.details.episode_buttons[0].get_child().get_last_child().get_first_child()
    assert "Watched" in episode_label.get_label()
    window.handle_action(Action.BACK)
    assert window.get_focus() == resume_row[0]

    window.handle_action(Action.DPAD_DOWN)  # the catalog row remembers its "See All" card
    assert window.get_focus() == movies[2]
    window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == movies[1]
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.details.library_button.get_sensitive())
    window.details.library_button.emit("clicked")
    wait_for(lambda: window.details.library_button.get_label() == "Remove from Library")
    assert profile.list_library()[0].meta_id == "tt02"
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    assert window.get_focus() == movies[1]

    window.handle_action(Action.OK_LONG)
    wait_for(lambda: any(pop.get_visible() for pop in iter_popovers(window)))
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    assert popover.get_child().get_first_child().get_label() == "Remove from Library"
    popover.get_child().get_last_child().emit("clicked")
    wait_for(lambda: any(item.meta_id == "tt02" and item.watched for item in profile.list_progress()))
    assert window.get_focus() == movies[1]

    window.open_section("Search")
    assert window.section() == "Search"
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    assert window.get_focus() == movies[1]
    scroll = window.home.scroll.get_vadjustment()
    if scroll.get_upper() - scroll.get_page_size() <= scroll.get_lower():
        scroll.set_upper(scroll.get_page_size() + 100)
    scroll.set_value(scroll.get_lower() + 20)
    window.handle_action(Action.BACK)
    assert scroll.get_value() == scroll.get_lower()
    assert window.exit_toast is None
    scroll.set_value(scroll.get_lower() + 20)
    window.rail.buttons["Home"].emit("clicked")
    assert scroll.get_value() == scroll.get_lower()
    window.handle_action(Action.BACK)
    assert window.exit_toast is not None
    window.close()

    # Relaunch with multiple profiles and select the second row by D-pad.
    profiles = [db.add_profile(f"Viewer {index}") for index in range(4)]
    window = CinemaWindow(app, enable_cec=False, database=db)
    window.present()
    wait_for_idle()
    assert window.section() == "Choose a profile"
    assert window.get_focus() == window.cards["Choose a profile"][0]
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == window.cards["Choose a profile"][4]
    window.handle_action(Action.OK_SHORT)
    assert window.section() == "Home"
    assert window.active_profile.profile_id == profiles[-1].id
    window.open_section("Settings")
    hub = window.settings_hub
    categories = hub.category_buttons
    assert window.get_focus() == categories["Profiles"]
    assert hub.stack.get_visible_child_name() == "Profiles"
    window.handle_action(Action.OK_SHORT)  # OK on a category enters its pane
    assert window.get_focus() == hub.rows["Profiles"][0]
    window.handle_action(Action.OK_SHORT)  # Manage profiles
    assert window.section() == "Profiles"
    window.handle_action(Action.OK_SHORT)
    window.handle_action(Action.OK_SHORT)  # type A on the on-screen keyboard
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    assert popover.get_child().get_first_child().get_text() == "A"
    window.handle_action(Action.BACK)
    assert not popover.get_visible()
    window.handle_action(Action.BACK)
    assert window.section() == "Settings"
    assert window.get_focus() == hub.rows["Profiles"][0]
    window.handle_action(Action.BACK)  # Back from a row returns to its category
    assert window.get_focus() == categories["Profiles"]

    # The right pane follows the focused category; Right enters it, Left returns.
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == categories["Appearance"]
    assert hub.stack.get_visible_child_name() == "Appearance"
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == hub.rows["Appearance"][0]
    window.handle_action(Action.OK_SHORT)  # Theme: Cinema -> Cobalt
    wait_for(lambda: window.appearance.theme == "Cobalt")
    assert window.active_profile.get_setting("appearance")["theme"] == "Cobalt"
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)  # OLED black switch
    wait_for(lambda: window.appearance.oled and not window.busy
             and window.get_focus() == hub.rows["Appearance"][2])
    window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == categories["Appearance"]

    categories["Playback"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    wait_for(lambda: window.settings_values.get("next_episode") is True)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)  # Next-episode autoplay off
    wait_for(lambda: window.active_profile.get_setting("next_episode") is False
             and window.settings_values.get("next_episode") is False)
    assert window.get_focus() == hub.rows["Playback"][2]

    categories["Subtitles"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)  # Size: Default -> Large
    wait_for(lambda: window.active_profile.get_setting("sub_scale") == 1.25
             and window.settings_values.get("sub_scale") == 1.25 and not window.busy)

    categories["Home"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)
    assert window.section() == "Home rows"
    wait_for(lambda: window.cards["Home rows"][0].get_label() == "Continue Watching · Shown")
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.popover is not None)
    window.handle_action(Action.OK_SHORT)  # Hide row
    wait_for(lambda: window.cards["Home rows"][0].get_label() == "Continue Watching · Hidden")
    assert window.active_profile.get_setting("home_rows")["hidden"] == ["continue"]
    window.handle_action(Action.BACK)
    assert window.page_focus() == hub.rows["Home"][0]

    categories["Subtitles"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)  # Style and preview
    assert window.section() == "Subtitles"
    wait_for(lambda: len(window.cards["Subtitles"]) > 2
             and window.cards["Subtitles"][2].get_label() == "Bold · Off")
    assert window.cards["Subtitles"][0].get_label() == "Size · Large"
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.cards["Subtitles"][2].get_label() == "Bold · On"
             and window.page_focus() == window.cards["Subtitles"][2])
    assert window.active_profile.get_setting("subtitle_style")["bold"] is True
    css = window.subtitle_css.to_string()
    assert "font-weight: bold" in css or "font-weight: 700" in css
    window.handle_action(Action.BACK)
    assert window.page_focus() == hub.rows["Subtitles"][1]

    categories["About"].grab_focus()
    assert hub.stack.get_visible_child_name() == "About"
    assert hub.rows["About"] == []  # information only, nothing to focus
    wait_for(lambda: window.settings_values.get("commit"))

    window.images.directory = tmp_path / "images"
    window.images.directory.mkdir()
    cache_file = window.images.directory / "poster.img"
    cache_file.touch()
    categories["Advanced"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)
    assert window.page_focus().get_label() == "Cancel"
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: not cache_file.exists() and not window.busy)

    def manifest(url):
        return {
            "id": url, "name": "Example" if "example" in url else "Cinemeta",
            "version": "1.0.0", "types": ["movie"], "resources": ["meta"], "catalogs": [],
        }

    monkeypatch.setattr(window.addon_client, "fetch_manifest", manifest)
    window.open_section("Settings")
    categories["Addons"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)  # Manage addons

    def wait_for_addons(count):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            rows = window.addon_rows
            if (len(rows) == count + 1 and rows[0][-1].get_label() == "Add Addon"
                    and rows[0][-1].get_sensitive()):
                return
            time.sleep(0.01)
        pytest.fail("Addons view did not finish updating")

    wait_for_addons(1)
    assert [button.get_label() for button in window.addon_rows[0]] == \
        ["Refresh", "Delete all", "Add Addon"]
    # Cinemeta is first, so its Up button is disabled and left out of the D-pad grid.
    assert [button.get_label() for button in window.addon_rows[1]] == ["Edit", "Disable", "Delete"]
    assert window.get_focus() == window.addon_rows[0][-1]
    window.handle_action(Action.OK_SHORT)  # Add Addon
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    entry = popover.get_child().get_first_child().get_next_sibling()
    window.handle_action(Action.OK_SHORT)
    assert entry.get_text() == "a"
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)
    assert entry.get_text() == "ab"
    entry.set_text("stremio://example.test/manifest.json")
    entry.emit("activate")
    wait_for_addons(2)
    assert [button.get_label() for button in window.addon_rows[2]] == ["Edit", "Disable", "Delete", "Up"]

    # Grid navigation: Down from the header lands in the first addon's row.
    window.addon_rows[0][0].grab_focus()
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == window.addon_rows[1][0]
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus().get_label() == "Disable"
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: len(window.addon_rows) == 3 and window.get_focus() is not None
             and window.get_focus().get_label() == "Enable")
    assert [addon.enabled for addon in window.active_profile.list_addons()] == [True, False]
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus().get_label() == "Up"
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.active_profile.list_addons()[0].url ==
             "https://example.test/manifest.json" and len(window.addon_rows) == 3)
    window.handle_action(Action.DPAD_LEFT)
    window.handle_action(Action.DPAD_LEFT)
    window.handle_action(Action.DPAD_LEFT)
    window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == window.rail.buttons["Settings"]
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.BACK)
    assert window.section() == "Settings"
    assert window.get_focus() == hub.rows["Addons"][0]
    window.handle_action(Action.BACK)  # row -> category
    assert window.get_focus() == categories["Addons"]
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    window.close()
