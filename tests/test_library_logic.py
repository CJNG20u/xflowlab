from datetime import datetime, timezone

from src.db import Progress
from src.library_logic import (
    bulk_marks, completion, episodes, load_view, matches, recently_watched, sort_items, status,
    watch_states,
)

SERIES = {"id": "tt1", "type": "series", "name": "Show", "videos": [
    {"id": "tt1:0:1", "season": 0}, {"id": "tt1:1:1", "season": 1},
    {"id": "tt1:1:2", "season": 1}, {"id": "tt1:2:1", "season": 2}]}
MOVIE = {"id": "tt9", "type": "movie", "name": "Alpha", "year": "1999", "imdbRating": "7.1"}
OTHER = {"id": "tt8", "type": "movie", "name": "beta", "releaseInfo": "2020", "imdbRating": "8"}
PROGRESS = [
    Progress("series", "tt1", "tt1:1:1", 0, 0, True, "2026-11-02"),
    Progress("series", "tt1", "tt1:1:2", 30, 100, False, "2026-11-03"),
    Progress("movie", "tt9", "", 100, 100, True, "2026-11-01"),
]


def test_states_status_and_completion():
    states = watch_states(PROGRESS)
    assert completion(SERIES, states[("series", "tt1")]) == (1, 3)  # specials excluded
    assert status(SERIES, states[("series", "tt1")]) == "In progress"
    assert status(MOVIE, states[("movie", "tt9")]) == "Watched"
    assert status(OTHER, None) == "Unwatched"
    assert completion({"type": "series", "id": "x"}, None) is None  # unknown, not 0 %
    assert matches(SERIES, states[("series", "tt1")], "In progress")
    assert matches(OTHER, None, "Unwatched") and not matches(OTHER, None, "Series")


def test_sorts():
    states = watch_states(PROGRESS)
    items = [OTHER, SERIES, MOVIE]
    assert [m["id"] for m in sort_items(items, "Title", states)] == ["tt9", "tt8", "tt1"]
    assert [m["id"] for m in sort_items(items, "Year", states)] == ["tt8", "tt9", "tt1"]
    assert [m["id"] for m in sort_items(items, "Rating", states)] == ["tt8", "tt9", "tt1"]
    assert [m["id"] for m in sort_items(items, "Last watched", states)][:2] == ["tt1", "tt9"]
    assert sort_items(items, "Recently added", states) == items


def test_bulk_marks_and_recent():
    now = datetime(2026, 11, 29, tzinfo=timezone.utc)
    marks = bulk_marks(SERIES, 1, True, now)
    assert [m.video_id for m in marks] == ["tt1:1:1", "tt1:1:2"] and all(m.watched for m in marks)
    assert [m.video_id for m in bulk_marks(SERIES, None, False, now)] == episodes(SERIES)
    assert episodes(SERIES, 0) == ["tt1:0:1"]
    assert recently_watched(PROGRESS) == [("series", "tt1"), ("movie", "tt9")]
    assert load_view({"filter": "Watched", "sort": "x"}) == ("Watched", "Recently added")


def test_recent_row_is_opt_in():
    from src.home_rows import RowLayout

    layout = RowLayout()
    assert layout.visible("continue") and not layout.visible("recent")
    shown = layout.toggled("recent")
    assert shown.visible("recent") and RowLayout.load(shown.dump()) == shown
    assert not shown.toggled("recent").visible("recent")
    moved = shown.moved(["continue", "recent"], "recent", -1)
    assert moved.order == ("recent", "continue") and moved.visible("recent")
    assert RowLayout.load({"shown": ["recent", "bogus"]}).shown == frozenset({"recent"})


def test_up_next_candidates_and_next_episode():
    from src.db import Progress
    from src.library_logic import next_episode, up_next_candidates

    def p(meta, video, watched, pos=0.0, at="2026-11-01"):
        return Progress("series", meta, video, pos, 100, watched, at)

    progress = [p("tt1", "tt1:1:1", True, at="2026-11-02"),
                p("tt1", "tt1:1:2", True, at="2026-11-05"),
                p("tt2", "tt2:1:1", True), p("tt2", "tt2:1:2", False, 40.0),  # in Continue
                p("tt3", "tt3:2:1", True, at="2026-11-09"),
                Progress("movie", "tt9", "tt9", 0, 100, True, "2026-11-10")]
    assert up_next_candidates(progress) == [("tt3", "tt3:2:1"), ("tt1", "tt1:1:2")]

    meta = {"videos": [
        {"id": "tt1:0:1", "season": 0, "episode": 1},
        {"id": "tt1:1:2", "season": 1, "episode": 2},
        {"id": "tt1:1:1", "season": 1, "episode": 1},
        {"id": "tt1:1:3", "season": 1, "episode": 3, "released": "2026-10-01T00:00:00.000Z"},
        {"id": "tt1:2:1", "season": 2, "episode": 1, "released": "2027-01-01T00:00:00.000Z"},
    ]}
    assert next_episode(meta, "tt1:1:2", set(), "2026-11-29")["id"] == "tt1:1:3"
    assert next_episode(meta, "tt1:1:2", {"tt1:1:3"}, "2026-11-29") is None  # S2 not aired
    assert next_episode(meta, "tt1:1:2", {"tt1:1:3"}, "2027-02-01")["id"] == "tt1:2:1"
    assert next_episode(meta, "tt1:9:9", set()) is None


def test_upcoming_episodes_followed_series_and_labels():
    from src.db import Progress
    from src.library_logic import air_label, followed_series, upcoming_episodes

    progress = [Progress("series", "tt1", "tt1:1:1", 0, 100, True, "2026-11-01"),
                Progress("series", "tt2", "tt2:1:1", 30, 100, False, "2026-11-20"),
                Progress("series", "tt3", "tt3:1:1", 0, 100, False, "2026-11-25"),  # untouched
                Progress("movie", "tt9", "", 0, 100, True, "2026-11-28")]
    assert followed_series(progress) == ["tt2", "tt1"]
    meta = {"videos": [
        {"id": "a", "season": 1, "episode": 1, "released": "2026-11-28T00:00:00.000Z"},
        {"id": "c", "season": 1, "episode": 3, "released": "2026-12-05T01:00:00.000Z"},
        {"id": "b", "season": 1, "episode": 2, "released": "2026-11-29T00:00:00.000Z"},
        {"id": "s", "season": 0, "episode": 1, "released": "2026-11-30T00:00:00.000Z"},
        {"id": "late", "season": 1, "episode": 9, "released": "2026-12-20T00:00:00.000Z"},
    ]}
    assert [(date, video["id"]) for date, video in upcoming_episodes(meta, "2026-11-29")] == [
        ("2026-11-29", "b"), ("2026-12-05", "c")]
    assert air_label("2026-11-29", "2026-11-29") == "Today"
    assert air_label("2026-11-30", "2026-11-29") == "Tomorrow"
    assert air_label("2026-12-03", "2026-11-29") == "Thu 3 Dec"
    assert air_label("bad", "2026-11-29") == ""
