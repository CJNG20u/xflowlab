"""Split stream picker: chips, badge ordering and filtering (runs under Xvfb in the RPM build)."""
import os

import pytest


def test_streams_view_chips_and_order():
    if not os.environ.get("DISPLAY"):
        pytest.skip("GTK integration requires Xvfb")
    import gi
    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk

    from src.addons import AddonResult
    from src.db import Addon
    from src.views.streams import StreamsView

    played = []
    chips = []
    view = StreamsView("Streams · Movie", lambda stream, addon: played.append((stream.url, addon)),
                       lambda: None, lambda: None, lambda: None,
                       meta={"id": "tt1", "type": "movie", "name": "Movie"},
                       chip="Second", chip_changed=chips.append)
    window = Gtk.Window(child=view)
    window.present()
    first = Addon(1, "https://one/manifest.json", None, 0, True)
    second = Addon(2, "https://two/manifest.json", None, 1, True)
    view.add_result(AddonResult(0, first, "First", [
        {"url": "https://a/720", "title": "Movie 720p 1.2 GB"},
        {"url": "https://a/4k", "title": "Movie 2160p HDR Atmos 20 GB"},
        {"infoHash": "abc", "title": "Torrent 1080p"},
    ]))
    assert list(view.chips) == ["All", "First"]
    assert view.chip == "All"
    view.add_result(AddonResult(1, second, "Second", [{"url": "https://b/1080", "title": "1080p"}]))
    view.finish()
    # The remembered chip applies once that addon answers.
    assert view.chip == "Second"
    assert [chip.get_label() for chip in view.chips.values()] == [
        "All (4)", "First (3)", "Second (1)"]
    assert len(view.visible_cards()) == 1
    view.chips["All"].emit("clicked")
    assert chips == ["All"]
    urls = [view.entries[key].stream.url for key in view.ordered()]
    # Addon order, then resolution; the torrent is listed but not playable.
    assert urls == ["https://a/4k", "", "https://a/720", "https://b/1080"]
    assert len(view.visible_cards()) == 3
    view.visible_cards()[0].emit("clicked")
    assert played == [("https://a/4k", 1)]
    window.destroy()
