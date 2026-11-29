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


def test_window():
    import os
    if not os.environ.get("DISPLAY"):
        pytest.skip("GTK integration requires Xvfb")
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib
    from src.window import CinemaWindow
    from src.remote_input import Action

    app = Adw.Application(application_id="io.github.cjng20u.xcinemalab.test")
    app.register()
    window = CinemaWindow(app, enable_cec=False)
    window.present()
    context = GLib.MainContext.default()
    while context.pending():
        context.iteration(False)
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
