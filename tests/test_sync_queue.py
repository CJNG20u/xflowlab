from src.db import Progress
from src.sync_queue import MAX_ATTEMPTS, add, failed, load, progress

ITEM = Progress("series", "tt1", "tt1:1:1", 0, 0, True, "2026-11-29")


def test_queue_replaces_and_drops():
    entries = add(None, "watched", ITEM)
    entries = add(entries, "unwatched", ITEM)  # the newest change wins
    assert [entry["kind"] for entry in entries] == ["unwatched"]
    assert progress(entries[0]) == ITEM
    assert load([{"kind": "bogus", "item": {}}, "junk"]) == []
    entry = entries[0]
    for _ in range(MAX_ATTEMPTS - 1):
        entries = failed(entries, entry)
        entry = entries[0]
    assert entries[0]["attempts"] == MAX_ATTEMPTS - 1
    assert failed(entries, entries[0]) == []  # given up, no endless retries


def test_trakt_flush(tmp_path):
    from src.db import Database
    from src.trakt import TraktClient, TraktError
    from src.sync_queue import QUEUE_SETTING

    db = Database(tmp_path / "x.db")
    profile = db.for_profile(db.initialize()[0].id)
    other = Progress("movie", "tt2", "", 0, 0, True, "2026-11-29")
    profile.set_setting(QUEUE_SETTING, add(add(None, "watched", ITEM), "unwatched", other))
    client = TraktClient("id", "secret")
    calls = []

    def push(_profile, item, *, remove=False):
        calls.append((item.meta_id, remove))
        if item.meta_id == "tt2":
            raise TraktError("Could not reach Trakt.")

    client.push_watched = push
    assert client.flush(profile) == (1, 1)
    assert calls == [("tt1", False), ("tt2", True)]
    assert load(profile.get_setting(QUEUE_SETTING))[0]["attempts"] == 1
