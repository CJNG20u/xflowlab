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
    from src.db import Database
    from src.window import CinemaWindow
    from src.remote_input import Action

    app = Adw.Application(application_id="io.github.cjng20u.xcinemalab.test")
    app.register()
    db = Database(tmp_path / "test.db")
    window = CinemaWindow(app, enable_cec=False, database=db)
    window.present()
    context = GLib.MainContext.default()
    def wait_for_idle():
        timeout = time.monotonic() + 5
        while window.busy and time.monotonic() < timeout:
            context.iteration(False)
            time.sleep(0.01)
        assert not window.busy
        while context.pending():
            context.iteration(False)

    wait_for_idle()
    window.cards["Home"][0].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == window.cards["Home"][1]
    window.open_section("Search")
    assert window.section() == "Search"
    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    assert window.get_focus() == window.cards["Home"][1]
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
    from src.remote_input import iter_popovers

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
