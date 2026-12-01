import pytest

from src.metadata import trailer_id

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

    assert list(THEMES) == ["Nuvio", "Cinema", "Cobalt", "Emerald", "Sunset", "Mono"]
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
    from gi.repository import Gio, GLib
    from src.addons import AddonClient
    from src.db import Database, Progress
    from src.main import CinemaApplication
    from src.window import CinemaWindow
    import json
    from src.remote_input import Action, iter_popovers

    def iter_widgets(widget):
        yield widget
        child = widget.get_first_child()
        while child is not None:
            yield from iter_widgets(child)
            child = child.get_next_sibling()

    app = CinemaApplication()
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

    def catalog(_client, _url, _type, catalog_id, extras=None, *, refresh=False):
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

    monkeypatch.setattr("src.updates.latest", lambda *args, **kwargs: None)  # no GitHub in CI
    monkeypatch.setattr(AddonClient, "fetch_manifest", catalog_manifest)
    monkeypatch.setattr(AddonClient, "catalog", catalog)
    monkeypatch.setattr(AddonClient, "_resource", meta)
    profile = db.for_profile(db.initialize()[0].id)
    profile.put_progress(Progress("series", "tt03", "tt03:2:1", 30, 100, False, "2026-11-29"))
    profile.put_progress(Progress("series", "tt03", "tt03:1:1", 100, 100, True, "2026-11-28"))
    window = CinemaWindow(app, enable_cec=False, database=db)
    window.present()
    assert window.active_profile is None
    app.open([Gio.File.new_for_uri("xflowlab://movie/tt0133093")], "")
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

    wait_for(lambda: window.section() == "Details")
    wait_for(lambda: window.get_focus() == window.details.play_button)
    assert window.details.meta["id"] == "tt0133093"
    assert window.active_profile.profile_id == profile.profile_id
    import subprocess
    import sys
    from threading import Barrier, Event

    from src import deep_links
    from src.metadata import MetadataError

    baseline = deep_links.resolve
    entered, release = Event(), Event()
    calls = []

    def resolve(link, *args, **kwargs):
        calls.append(link.imdb)
        if link.imdb == "tt0000001":
            entered.set()
            assert release.wait(5)
        if link.imdb == "tt0000002" and not kwargs.get("refresh"):
            raise MetadataError("Metadata timed out.")
        return baseline(link, *args, **kwargs)

    def open_uri(uri):
        app.open([Gio.File.new_for_uri(uri)], "")

    with monkeypatch.context() as patch:
        patch.setattr(deep_links, "resolve", resolve)
        for index in range(52):
            kind = "series" if index % 4 in (0, 1) else "movie"
            item_id = "tt0944947" if kind == "series" else "tt0133093"
            previous = window.details
            if index % 10 == 0:
                window.set_visible(False)
            uri = f"xflowlab://{kind}/{item_id}"
            # Exercise the primary instance's D-Bus Open handler from a second process.
            with subprocess.Popen(
                [sys.executable, "-c",
                 "import sys; from gi.repository import Gio; "
                 "app = Gio.Application(application_id=sys.argv[1], "
                 "flags=Gio.ApplicationFlags.HANDLES_OPEN); "
                 "raise SystemExit(app.run([sys.argv[0], sys.argv[2]]))",
                 app.get_application_id(), uri],
            ) as caller:
                wait_for(lambda: caller.poll() is not None)
                assert caller.returncode == 0
            wait_for(lambda: window.details is not previous and window.details is not None)
            assert app.get_windows() == [window] and window.get_mapped()
            assert window.details.meta["id"] == item_id
            assert window.details.meta["type"] == kind
            assert window.nav.get_navigation_stack().get_n_items() == 2
            assert previous.get_root() is None
            assert window.popover is None and not window.busy
            assert len(window.details_jobs) <= 5

        browse_started, browse_release = Barrier(7), Event()

        def slow_browse():
            browse_started.wait(5)
            browse_release.wait(10)

        # The old path queued title lookups behind these six blocked browse jobs.
        for _ in range(6):
            window.browse_worker.submit(slow_browse)
        try:
            browse_started.wait(5)
            previous = window.details
            open_uri("xflowlab://movie/tt0133093")
            wait_for(lambda: window.details is not previous)
            assert window.details.meta["id"] == "tt0133093"
        finally:
            browse_release.set()

        previous = window.details
        open_uri("xflowlab://movie/tt0000001")
        try:
            wait_for(entered.is_set)
            running = window.title_job
            for index in range(50):
                open_uri(f"xflowlab://movie/tt{index + 100:07}")
            open_uri("xflowlab://series/tt0944947")
            assert window.title_job is running and window.title_cancel.is_set()
            assert window.pending_title_link.imdb == "tt0944947"
        finally:
            release.set()
        wait_for(lambda: window.details is not previous)
        assert window.details.meta["id"] == "tt0944947"
        assert calls[-2:] == ["tt0000001", "tt0944947"]

        open_uri("xflowlab://movie/tt0000002")
        wait_for(lambda: window.title_job is None)
        assert window.title_link_dialog is window.popover
        assert window.get_focus().get_label() == "Retry"
        window.handle_action(Action.BACK)
        assert window.popover is None
        open_uri("xflowlab://movie/tt0000002")
        wait_for(lambda: window.title_job is None)
        window.handle_action(Action.OK_SHORT)
        wait_for(lambda: window.details.meta["id"] == "tt0000002")
        assert window.popover is None
        open_uri("xflowlab://movie/tt0000002")
        wait_for(lambda: window.title_job is None)
        open_uri("xflowlab://movie/tt0133093")
        wait_for(lambda: window.details.meta["id"] == "tt0133093")
        assert window.popover is None

    window.handle_action(Action.BACK)
    assert window.section() == "Home"
    wait_for_idle()
    # Every generated stylesheet parses cleanly in GTK (no dropped focus/panel rules).
    from gi.repository import Gtk
    from src.theme import THEMES, Appearance, themed_css
    css_errors = []
    provider = Gtk.CssProvider()
    provider.connect("parsing-error", lambda _p, _s, error: css_errors.append(error.message))
    for theme in THEMES:
        for extra in ({}, {"oled": True, "reduce_motion": True},
                      {"focus_gradient": False, "accent": "#123456"}):
            provider.load_from_data(themed_css(Appearance.load({"theme": theme, **extra}),
                                               1.5).encode())
    assert css_errors == []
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
    from src.views.text_input import text_editor

    form, entry = text_editor("", lambda _: None, submit="Install")
    window.show_popover(resume_row[0], form, entry, title="Install addon")
    assert entry.focused() and not entry.keys.get_visible()
    window.handle_action(Action.OK_SHORT)
    assert window.get_focus() is entry.keys.first
    entry.keys.first.emit("clicked")
    assert entry.get_text() == "1"
    window.handle_action(Action.BACK)
    assert window.popover is not None and entry.focused() and not entry.keys.get_visible()
    wait_for(lambda: form.actions.get_height() > 0)
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus().is_ancestor(form.actions)
    window.handle_action(Action.BACK)
    assert window.popover is None and window.get_focus() is resume_row[0]
    assert window.exit_toast is None

    # A link received during text entry waits for the form to close.
    form, entry = text_editor("", lambda _: None)
    window.show_popover(resume_row[0], form, entry, title="New profile")
    window.handle_action(Action.OK_SHORT)
    app.open([Gio.File.new_for_uri("xflowlab://series/tt0944947")], "")
    assert window.section() == "Home" and window.pending_title_link is not None
    window.handle_action(Action.BACK)
    assert window.popover is not None and window.pending_title_link is not None
    window.handle_action(Action.BACK)
    wait_for(lambda: window.section() == "Details" and bool(window.details.seasons))
    assert window.details.meta["id"] == "tt0944947"
    assert window.active_profile.profile_id == profile.profile_id
    window.handle_action(Action.BACK)
    assert window.section() == "Home" and window.get_focus() == resume_row[0]

    from src import parental
    with monkeypatch.context() as restricted:
        restricted.setattr(parental, "current", parental.Lock(limit="12", unrated="Block"))
        window.open_title_uris(["xflowlab://movie/tt0133093"])
        assert window.popover is not None
        wait_for(lambda: window.popover is None)
        assert window.section() == "Home" and window.get_focus() == resume_row[0]

    # Ambient mode: starts after the idle time, the next press only wakes the screen.
    from src.ambient_prefs import AmbientPrefs
    window.ambient_prefs = AmbientPrefs(mode="Black", timeout_min=2)
    window.last_input -= 121
    window.check_idle()
    assert window.ambient.active
    window.handle_action(Action.DPAD_DOWN)
    assert not window.ambient.active and window.get_focus() == resume_row[0]
    window.ambient_prefs = AmbientPrefs()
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
    # The trailer button only appears when the meta has a trailer.
    assert window.details.trailer_button.get_visible() == bool(
        trailer_id(window.details.meta))
    # Opening the picker from Details and backing out keeps the initiating action focused.
    details = window.details
    details.play_button.grab_focus()
    window.handle_action(Action.OK_SHORT)
    assert window.section() == "Streams"
    window.handle_action(Action.BACK)
    assert window.section() == "Details" and window.details is details
    assert window.get_focus() == details.play_button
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
    assert popover is window.popover and window.scrim.get_visible()  # centred, dimmed dialog
    assert popover.body.get_first_child().get_label() == "Remove from Library"
    popover.body.get_last_child().emit("clicked")
    wait_for(lambda: not window.scrim.get_visible())
    wait_for(lambda: any(item.meta_id == "tt02" and item.watched for item in profile.list_progress()))
    assert window.get_focus() == movies[1]

    window.open_section("Search")
    assert window.section() == "Search"
    assert window.page_focus() is window.search.entry
    search = window.search
    assert not search.entry.keys.get_visible()
    window.handle_action(Action.OK_SHORT)
    assert search.entry.keys.get_visible()
    window.handle_action(Action.BACK)
    assert not search.entry.keys.get_visible()
    assert window.page_focus() is search.entry and window.section() == "Search"
    search.entry.emit("activate")
    assert search.entry.keys.get_visible()
    search.entry.set_text("Movie")
    search.search_button.emit("clicked")
    assert not search.entry.keys.get_visible()
    assert window.get_focus() is search.search_button
    wait_for(lambda: bool(search.results["movie"].buttons))
    assert search.queries[0] == "Movie" and "search" in fetched_catalogs
    search.entry.grab_focus()
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() is window.search.search_button
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() is window.search.search_actions[-1]
    window.handle_action(Action.DPAD_UP)
    assert window.page_focus() is window.search.entry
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
    from threading import get_ident
    stopped_on = []
    stopped = Event()

    class Phone:
        def stop(self):
            stopped_on.append(get_ident())
            stopped.set()

    window.phone = Phone()
    window.close()
    assert stopped.wait(5)
    assert stopped_on != [get_ident()]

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
    wait_for(lambda: window.section() == "Home" and window.active_profile is not None)
    assert window.active_profile.profile_id == profiles[-1].id
    from src.db import ProfileData
    original_addons = ProfileData.list_addons
    load_fails = True

    def list_addons(profile):
        if load_fails:
            raise OSError("Settings read failed")
        return original_addons(profile)

    hub = window.settings_hub
    with monkeypatch.context() as patch:
        patch.setattr(ProfileData, "list_addons", list_addons)
        window.open_section("Settings")
        wait_for(lambda: bool(hub.rows.get("Playback")))
        window.handle_action(Action.DPAD_DOWN)
        assert hub.current == "Content & Discovery"
        assert hub.entry_row(hub.current) is not None
        load_fails = False
        window.handle_action(Action.DPAD_RIGHT)
        window.handle_action(Action.OK_SHORT)
        wait_for(lambda: bool(window.settings_values))
        hub.category_buttons["Profiles"].grab_focus()
    categories = hub.category_buttons
    assert list(categories) == ["Profiles", "Content & Discovery", "Appearance", "Playback",
                                "Tracking", "Advanced", "About"]
    assert not window.rail.get_visible()  # the floating Settings panel replaces the rail
    assert window.pages["Settings"].has_css_class("panel-page")

    def titled(pane, name):
        for button in hub.rows[pane]:
            widget = button.get_child().get_first_child()
            while widget is not None:
                if isinstance(widget, Gtk.Box) and isinstance(widget.get_first_child(), Gtk.Label) \
                        and widget.get_first_child().get_label() == name:
                    return button
                widget = widget.get_next_sibling()
        raise AssertionError(f"no row {name} in {pane}")

    assert window.get_focus() == categories["Profiles"]
    wait_for(lambda: bool(hub.rows.get("Profiles")))
    assert hub.stack.get_visible_child_name() == "Profiles"
    window.handle_action(Action.DPAD_LEFT)  # nothing to the left of the categories
    assert window.get_focus() == categories["Profiles"]
    window.handle_action(Action.OK_SHORT)  # OK on a category enters its pane
    assert window.get_focus() == hub.rows["Profiles"][0]
    assert hub.rows["Profiles"][0] == titled("Profiles", "PIN")
    titled("Profiles", "Who's watching").grab_focus()
    window.handle_action(Action.OK_SHORT)  # Who's watching
    assert window.section() == "Profiles"
    assert not window.rail.get_visible()
    window.handle_action(Action.OK_SHORT)
    window.handle_action(Action.OK_SHORT)  # open the fallback
    window.handle_action(Action.OK_SHORT)  # type the first key
    dialog = window.popover
    assert dialog.form.entry.get_text() == "1"
    window.handle_action(Action.BACK)
    assert window.popover is dialog and not dialog.form.entry.keys.get_visible()
    window.handle_action(Action.BACK)
    assert window.popover is None
    assert not window.scrim.get_visible()
    window.handle_action(Action.BACK)
    assert window.section() == "Settings"
    assert window.get_focus() == titled("Profiles", "Who's watching")
    window.handle_action(Action.BACK)  # Back from a row returns to its category
    assert window.get_focus() == categories["Profiles"]

    # The right pane follows the focused category; Right enters it, Left returns.
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == categories["Content & Discovery"]
    assert hub.stack.get_visible_child_name() == "Content & Discovery"
    assert titled("Content & Discovery", "Media folders") is not None
    assert titled("Tracking", "Simkl client ID") is not None  # bring-your-own Simkl app
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == categories["Appearance"]
    assert categories["Appearance"].has_css_class("selected")
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == hub.rows["Appearance"][0]
    assert categories["Appearance"].has_css_class("selected")  # stays marked while in the pane
    window.handle_action(Action.OK_SHORT)  # Theme: Nuvio -> Cinema
    wait_for(lambda: window.appearance.theme == "Cinema")
    assert window.active_profile.get_setting("appearance")["theme"] == "Cinema"
    for _ in range(3):
        window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.OK_SHORT)  # OLED black switch
    wait_for(lambda: window.appearance.oled and not window.busy
             and window.get_focus() == hub.rows["Appearance"][3])
    window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == categories["Appearance"]
    window.handle_action(Action.DPAD_RIGHT)  # each category remembers its row
    assert window.get_focus() == hub.rows["Appearance"][3]
    window.handle_action(Action.DPAD_LEFT)

    categories["Playback"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    wait_for(lambda: window.settings_values.get("next_episode") is True)
    assert window.get_focus() == hub.rows["Playback"][0]
    window.handle_action(Action.OK_SHORT)  # Next-episode autoplay off
    wait_for(lambda: window.active_profile.get_setting("next_episode") is False
             and window.settings_values.get("next_episode") is False and not window.busy)
    assert window.get_focus() == hub.rows["Playback"][0]
    window.handle_action(Action.DPAD_LEFT)
    window.handle_action(Action.DPAD_RIGHT)
    assert window.get_focus() == hub.rows["Playback"][0]
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == titled("Playback", "Hardware decoding")
    window.handle_action(Action.DPAD_DOWN)  # the Player behaviour group follows
    assert window.get_focus() == titled("Playback", "Seek step")
    window.handle_action(Action.OK_SHORT)  # 10 s -> 15 s
    wait_for(lambda: not window.busy and window.active_profile.get_setting("playback", {})
             .get("seek_s") == 15)
    assert window.get_focus() == titled("Playback", "Seek step")
    titled("Playback", "Subtitle size").grab_focus()
    window.handle_action(Action.OK_SHORT)  # Size: Default -> Large
    wait_for(lambda: window.active_profile.get_setting("sub_scale") == 1.25
             and window.settings_values.get("sub_scale") == 1.25 and not window.busy)

    # Closing the PIN form invalidates a verification already running in the worker.
    from concurrent.futures import Future
    submitted = Future()
    unlocked = []
    with monkeypatch.context() as patch:
        patch.setattr(window.browse_worker, "submit", lambda *_: submitted)
        window.ask_pin(titled("Profiles", "PIN"), "Test PIN", "hash",
                       lambda: unlocked.append(True))
        window.popover.form.actions.get_last_child().emit("clicked")
        window.handle_action(Action.BACK)
        submitted.set_result(True)
        wait_for(lambda: window.popover is None)
        while context.pending():
            context.iteration(False)
        assert not unlocked

    home_rows = titled("Content & Discovery", "Home rows")
    home_rows.grab_focus()
    profile_type = type(window.active_profile)
    list_collections = profile_type.list_collections
    fail_read = True

    def collections(profile):
        if fail_read:
            raise OSError("Temporary collections read failure")
        return list_collections(profile)

    with monkeypatch.context() as patch:
        patch.setattr(profile_type, "list_collections", collections)
        window.handle_action(Action.OK_SHORT)
        assert window.section() == "Home rows"
        wait_for(lambda: window.cards["Home rows"][0].get_label() == "Retry")
        assert window.get_focus() == window.cards["Home rows"][0]
        fail_read = False
        window.handle_action(Action.OK_SHORT)
        wait_for(lambda: window.cards["Home rows"][0].get_label() == "Continue Watching · Shown")
    assert window.pages["Home rows"].has_css_class("panel-page")
    wait_for(lambda: window.cards["Home rows"][0].get_label() == "Continue Watching · Shown")
    assert window.cards["Home rows"][0].has_css_class("list-row")
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.popover is not None)
    window.handle_action(Action.OK_SHORT)  # Hide row
    wait_for(lambda: window.cards["Home rows"][0].get_label() == "Continue Watching · Hidden")
    assert window.active_profile.get_setting("home_rows")["hidden"] == ["continue"]
    window.handle_action(Action.BACK)
    assert window.page_focus() == titled("Content & Discovery", "Home rows")

    style = titled("Playback", "Subtitle style")
    style.grab_focus()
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
    assert window.page_focus() == titled("Playback", "Subtitle style")

    categories["About"].grab_focus()
    assert hub.stack.get_visible_child_name() == "About"
    assert hub.rows["About"] == [titled("About", name) for name in (
        "Check for updates", "How to update", "Check automatically", "Open-source components")]
    titled("About", "How to update").grab_focus()
    window.handle_action(Action.OK_SHORT)
    assert window.popover is not None and "dnf install" in window.popover.body \
        .get_first_child().get_child().get_child().get_label()
    window.handle_action(Action.BACK)
    assert window.popover is None
    wait_for(lambda: window.settings_values.get("commit"))

    window.images.directory = tmp_path / "images"
    window.images.directory.mkdir()
    cache_file = window.images.directory / "poster.img"
    cache_file.touch()
    categories["Advanced"].grab_focus()
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.DPAD_DOWN)
    window.handle_action(Action.DPAD_DOWN)
    assert window.get_focus() == titled("Advanced", "Clear image cache")
    window.handle_action(Action.OK_SHORT)
    assert window.page_focus().get_label() == "Cancel"  # the safe choice is focused first
    assert window.scrim.get_visible()
    window.handle_action(Action.DPAD_RIGHT)
    assert window.page_focus().get_label() == "Clear"
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: not cache_file.exists() and not window.busy)
    assert window.popover is None and not window.scrim.get_visible()

    def manifest(url):
        return {
            "id": url, "name": "Example" if "example" in url else "Cinemeta",
            "version": "1.0.0", "types": ["movie"], "resources": ["meta"], "catalogs": [],
        }

    monkeypatch.setattr(window.addon_client, "fetch_manifest", manifest)
    window.open_section("Settings")
    wait_for(lambda: not window.busy and window.settings_values.get("addon_list"))
    manage = titled("Content & Discovery", "Manage addons")
    titled("Content & Discovery", "Cinemeta")  # installed addons are listed in the pane
    manage.grab_focus()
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
    assert not window.rail.get_visible()
    assert [button.get_label() for button in window.addon_rows[0]] == \
        ["Refresh", "Check", "Delete all", "Add Addon"]
    # Cinemeta is first, so its Up button is disabled and left out of the D-pad grid.
    assert [button.get_label() for button in window.addon_rows[1]] == ["Edit", "Disable", "Delete"]
    assert window.get_focus() == window.addon_rows[0][-1]
    window.handle_action(Action.OK_SHORT)  # Add Addon
    form = window.popover.form
    entry = form.entry
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: entry.keys.first.get_width() > 0)
    window.handle_action(Action.OK_SHORT)
    assert entry.get_text() == "1"
    window.handle_action(Action.DPAD_RIGHT)
    window.handle_action(Action.OK_SHORT)
    assert entry.get_text() == "12"
    entry.set_text("stremio://example.test/manifest.json")
    form.actions.get_last_child().emit("clicked")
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
             "https://example.test/manifest.json" and len(window.addon_rows) == 3
             and window.get_focus() is window.addon_rows[1][0])
    for _ in range(4):
        window.handle_action(Action.DPAD_LEFT)
    assert window.get_focus() == window.addon_rows[1][0]  # Left stops at the first column
    window.handle_action(Action.BACK)
    assert window.section() == "Settings"
    wait_for(lambda: not window.busy and len(window.settings_values.get("addon_list", [])) == 2)
    assert window.get_focus() == titled("Content & Discovery", "Manage addons")
    window.handle_action(Action.BACK)  # row -> category
    assert window.get_focus() == categories["Content & Discovery"]
    window.handle_action(Action.BACK)
    assert window.section() == "Home"

    # A long link without spaces (addon URL, log path) must never widen the panel past the
    # screen; switches keep their size.
    window.active_profile.install_addon("https://" + "x" * 300 + ".test/manifest.json",
                                        json.dumps(manifest("https://long.test")))
    window.open_section("Settings")
    wait_for(lambda: not window.busy and len(window.settings_values.get("addon_list", [])) == 3)
    wait_for(lambda: window.settings_hub.get_width() > 0)
    from src import layout
    width = layout.current.px(1920)  # the screen the layout is scaled for
    # Without the fix the 300-character link alone forced the panel thousands of px wide.
    assert window.settings_hub.measure(Gtk.Orientation.HORIZONTAL, -1)[0] <= width
    hub = window.settings_hub
    column = hub.get_first_child()
    # The category column keeps its own width; all extra space goes to the pane.
    assert column.get_width() == column.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
    window.settings_hub.categories[2].grab_focus()  # Appearance: three switches
    wait_for(lambda: window.settings_hub.stack.get_visible_child_name() == "Appearance")
    toggle = next(widget for widget in iter_widgets(window.settings_hub.stack.get_visible_child())
                  if widget.has_css_class("toggle"))
    wait_for(lambda: toggle.get_width() > 0)
    assert toggle.get_width() < width / 10

    # Music joins the rail only after opting in, and works with no configured server.
    window.settings_hub.category_buttons["Appearance"].grab_focus()
    titled("Appearance", "Show Music in the menu").grab_focus()
    window.handle_action(Action.OK_SHORT)
    wait_for(lambda: window.rail.buttons["Music"].get_visible() and not window.busy)
    window.open_section("Music")
    assert window.section() == "Music"
    assert window.get_focus().get_label() == "Connect Music Server"
    window.handle_action(Action.OK_SHORT)
    assert window.popover is not None
    window.handle_action(Action.BACK)
    assert window.section() == "Music"
    assert window.get_focus().get_label() == "Connect Music Server"
    from src.music_library import MusicItem
    from src.views.now_playing import NowPlayingView
    window.music_queue.replace([MusicItem("song", "demo", "Current song", duration=120)])
    window.music_duration = 120
    window.music_active = True
    window.update_music_bar()
    assert window.music_bar.get_visible()
    window.handle_action(Action.INFO)
    playing = window.nav.get_visible_page().get_child()
    assert isinstance(playing, NowPlayingView)
    assert playing.song.get_label() == "Current song"
    assert not window.music_bar.get_visible()
    window.handle_action(Action.BACK)
    assert window.section() == "Music" and window.music_active
    assert window.music_playback_view is None and window.music_bar.get_visible()
    window.stop_music()
    wait_for(lambda: not window.music_stopping)
    window.handle_action(Action.BACK)
    assert window.section() == "Home"

    # A profile with a PIN opens only with the right PIN (checked off the main loop).
    from src.parental import Lock, hash_pin
    target = window.profiles[0]
    window.database.for_profile(target.id).set_setting(
        "profile_lock", Lock(pin=hash_pin("1234")).dump())
    current = window.active_profile.profile_id

    def press(keys):
        form = window.popover.form
        window.handle_action(Action.OK_SHORT)
        buttons = {button.get_label(): button for row in form.entry.keys.characters for button in row}
        for key in keys:
            buttons[key].emit("clicked")
        form.actions.get_last_child().emit("clicked")

    window.switch_profile(target)
    wait_for(lambda: window.popover is not None)
    press("9999")
    wait_for(lambda: window.popover is None)
    assert window.active_profile.profile_id == current  # wrong PIN: nothing changes
    window.switch_profile(target)
    wait_for(lambda: window.popover is not None)
    press("1234")
    wait_for(lambda: window.active_profile.profile_id == target.id)
    window.change_profiles(lambda: window.database.delete_profile(target.id))
    wait_for(lambda: window.section() == "Choose a profile")
    assert window.active_profile is None
    window.close()
