import pytest

from src.navigation import Back, BackPolicy, move_focus


def test_back_priority():
    policy = BackPolicy()
    assert policy.decide(0, overlay=True, playing=True, depth=2) == Back.CLOSE_OVERLAY
    assert policy.decide(0, overlay=False, playing=True, depth=2) == Back.STOP_PLAYER
    assert policy.decide(0, overlay=False, playing=False, depth=2) == Back.POP
    assert policy.decide(0, overlay=False, playing=False, depth=1) == Back.PROMPT
    assert policy.decide(2, overlay=False, playing=False, depth=1) == Back.EXIT


def test_timeout_and_reset():
    policy = BackPolicy()
    for now in (0, 2.01):
        assert policy.decide(now, overlay=False, playing=False, depth=1) == Back.PROMPT
    policy.reset()
    assert policy.decide(3, overlay=False, playing=False, depth=1) == Back.PROMPT


@pytest.mark.parametrize("zone,index,direction,count,section,expected", [
    ("sidebar", 0, "up", 3, 0, ("sidebar", 0)),
    ("sidebar", 0, "down", 3, 0, ("sidebar", 1)),
    ("sidebar", 1, "right", 3, 0, ("content", 0)),
    ("content", 0, "right", 3, 0, ("content", 1)),
    ("content", 2, "right", 3, 0, ("content", 2)),
    ("content", 0, "left", 3, 2, ("sidebar", 2)),
])
def test_focus(zone, index, direction, count, section, expected):
    assert move_focus(zone, index, direction, count, section) == expected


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

    def catalog(_client, _url, _type, catalog_id):
        fetched_catalogs.append(catalog_id)
        return [{"id": "tt01", "name": "Movie 1"}, {"id": "tt02", "name": "Movie 2"}]

    def meta(_client, _url, _resource, type_, item_id, extras=None):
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
    wait_for(lambda: len(window.home.focus_rows()) == 2 and
             len(window.home.focus_rows()[1]) == 2)
    resume_row, movies = window.home.focus_rows()
    assert fetched_catalogs == ["movies"]
    resume_row[0].grab_focus()
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.details.play_button.get_label() == "Resume")
    episode_summary = window.details.episode_buttons[0].get_child().get_last_child()
    assert episode_summary.get_last_child().get_fraction() == 0.3
    window.details.season_buttons[1].emit("clicked")
    episode_label = window.details.episode_buttons[0].get_child().get_last_child().get_first_child()
    assert "Watched" in episode_label.get_label()
    window.handle_action(Action.BACK)
    assert window.get_focus() == resume_row[0]

    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_RIGHT)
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
    window.handle_action(Action.OK_SHORT)
    assert window.section() == "Profiles"
    window.handle_action(Action.OK_SHORT)
    window.handle_action(Action.OK_SHORT)  # type A on the on-screen keyboard
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    assert popover.get_child().get_first_child().get_text() == "A"
    window.handle_action(Action.BACK)
    assert not popover.get_visible()
    def manifest(url):
        return {
            "id": url, "name": "Example" if "example" in url else "Cinemeta",
            "version": "1.0.0", "types": ["movie"], "resources": ["meta"], "catalogs": [],
        }

    monkeypatch.setattr(window.addon_client, "fetch_manifest", manifest)
    window.open_section("Settings")
    window.cards["Settings"][-1].emit("clicked")

    def wait_for_addons(count):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            while context.pending():
                context.iteration(False)
            buttons = window.cards["Addons"]
            if len(buttons) == count and buttons[0].get_label() == "Install by URL":
                return
            time.sleep(0.01)
        pytest.fail("Addons view did not finish updating")

    wait_for_addons(2)
    assert window.cards["Addons"][1].get_child().get_first_child().get_label() == "Cinemeta"
    window.handle_action(Action.OK_SHORT)
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    entry = popover.get_child().get_first_child().get_next_sibling()
    entry.set_text("stremio://example.test/manifest.json")
    entry.emit("activate")
    wait_for_addons(3)
    assert window.cards["Addons"][2].get_child().get_first_child().get_label() == "Example"
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == window.cards["Addons"][2]
    window.handle_action(Action.OK_SHORT)
    popover = next(pop for pop in iter_popovers(window) if pop.get_visible())
    assert popover.get_child().get_first_child().get_label() == "Disable"
    window.handle_action(Action.BACK)
    window.handle_action(Action.BACK)
    assert window.section() == "Settings"
    window.close()
