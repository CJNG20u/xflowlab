import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from src.db import CINEMETA, MIGRATIONS, Database, Progress, TraktAuth


@pytest.fixture
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "data" / "cinema.db")
    database.initialize()
    return database


def test_first_run_and_profile_crud(db: Database) -> None:
    default, = db.initialize()
    assert default.name == "Default"
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (len(MIGRATIONS),)
    assert db.for_profile(default.id).list_addons()[0].url == CINEMETA
    with pytest.raises(ValueError, match="at least one"):
        db.delete_profile(default.id)
    with pytest.raises(ValueError, match="Enter a profile name"):
        db.add_profile("  ")
    second = db.add_profile(" Evening ")
    assert second.color != default.color
    db.rename_profile(second.id, "Weekend")
    assert [profile.name for profile in db.initialize()] == ["Default", "Weekend"]
    db.set_profile_color(second.id, "#b8336a")
    assert db.list_profiles()[1].color == "#b8336a"
    from src.theme import avatar_class
    assert avatar_class(db.list_profiles()[1].color) == "avatar-6"
    assert avatar_class(default.color) == "avatar-0" and avatar_class("bogus") == ""
    db.delete_profile(second.id)
    assert db.list_profiles() == [default]


def test_migration_failure_rolls_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = Database(tmp_path / "broken.db")
    monkeypatch.setattr("src.db.MIGRATIONS", (*MIGRATIONS, ("invalid SQL",)))
    with pytest.raises(sqlite3.OperationalError):
        db.initialize()
    with closing(sqlite3.connect(db.path)) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (0,)
        assert conn.execute("SELECT name FROM sqlite_master").fetchall() == []


def test_profile_data_isolation_and_cascade(db: Database) -> None:
    first, = db.list_profiles()
    second = db.add_profile("Second")
    a, b = db.for_profile(first.id), db.for_profile(second.id)
    progress = Progress("movie", "tt123", "", 10, 100, False, "2026-11-29 12:00:00")
    auth = TraktAuth("access", "refresh", 123, "viewer")

    a.put_addon(CINEMETA, "{}", 2, False)
    a.put_progress(progress)
    a.put_library("movie", "tt123", '{"name": "Movie"}')
    a.set_setting("next_episode", False)
    a.set_trakt_auth(auth)

    assert not a.list_addons()[0].enabled
    assert b.list_addons()[0].enabled
    assert a.list_progress() == [progress]
    assert b.list_progress() == []
    assert a.list_library()[0].meta_id == "tt123"
    assert b.list_library() == []
    assert a.get_setting("next_episode", True) is False
    assert b.get_setting("next_episode", True) is True
    assert a.get_trakt_auth() == auth
    assert b.get_trakt_auth() is None

    b.put_progress(progress)
    b.put_library("movie", "tt123", "{}")
    b.delete_progress("movie", "tt123")
    b.delete_library("movie", "tt123")
    b.delete_addon(CINEMETA)
    b.set_trakt_auth(auth)
    b.set_trakt_auth(None)
    assert b.list_progress() == b.list_library() == b.list_addons() == []
    assert b.get_trakt_auth() is None
    assert a.list_progress() and a.list_library() and a.list_addons()

    db.delete_profile(first.id)
    with closing(sqlite3.connect(db.path)) as conn:
        for table in ("addons", "progress", "library", "settings", "trakt_auth"):
            assert conn.execute(f"SELECT 1 FROM {table} WHERE profile_id = ?",
                                (first.id,)).fetchone() is None
    with pytest.raises(sqlite3.IntegrityError):
        a.set_setting("next_episode", True)


def test_backup_restore_round_trip(db: Database) -> None:
    first, = db.list_profiles()
    data = db.for_profile(first.id)
    data.set_setting("language", "en")
    second = db.add_profile("Saved")
    db.for_profile(second.id).set_setting("language", "fr")
    with closing(sqlite3.connect(db.path)) as wal:
        wal.execute("PRAGMA journal_mode = WAL")
        data.set_setting("language", "de")
        assert db.backup() == db.backup_path
        data.set_setting("language", "es")
        db.delete_profile(second.id)
        assert db.restore() == [first, second]
    assert db.for_profile(first.id).get_setting("language") == "de"
    assert db.for_profile(second.id).get_setting("language") == "fr"
    with pytest.raises(ValueError, match="restored"):
        data.set_setting("language", "persistence")
    # The state replaced by the restore was kept, privately.
    safety = db.path.with_name("xcinemalab-before-restore.sqlite3")
    assert safety.exists() and safety.stat().st_mode & 0o077 == 0
    assert db.backup_path.stat().st_mode & 0o077 == 0
    assert db.path.stat().st_mode & 0o077 == 0


def test_rejected_restore_preserves_live_db(db: Database) -> None:
    before = db.list_profiles()
    with pytest.raises(sqlite3.Error):
        db.restore()  # missing file
    assert not db.backup_path.exists()
    db.backup()
    with closing(sqlite3.connect(db.backup_path)) as conn, conn:
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(ValueError, match="Unsupported database version"):
        db.restore()
    with closing(sqlite3.connect(db.backup_path)) as conn, conn:
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS)}")
        conn.execute("DROP TABLE library")
    with pytest.raises(ValueError, match="unexpected database schema"):
        db.restore()
    assert db.list_profiles() == before


def test_replace_and_delete_all_addons(db: Database) -> None:
    profile = db.for_profile(db.initialize()[0].id)
    profile.install_addon("https://a.test/manifest.json", "{}")
    profile.install_addon("https://b.test/manifest.json", "{}")
    profile.toggle_addon(profile.list_addons()[1].id)
    # Editing a link keeps the addon's position and enabled state.
    profile.replace_addon("https://a.test/manifest.json", "https://a2.test/manifest.json", '{"x":1}')
    addons = profile.list_addons()
    assert [addon.url for addon in addons] == [
        CINEMETA, "https://a2.test/manifest.json", "https://b.test/manifest.json"]
    assert addons[1].enabled is False and addons[1].manifest_json == '{"x":1}'
    # Editing to a link that is already installed merges instead of failing.
    profile.replace_addon("https://a2.test/manifest.json", "https://b.test/manifest.json", "{}")
    assert [addon.url for addon in profile.list_addons()] == [CINEMETA, "https://b.test/manifest.json"]
    profile.delete_all_addons()
    assert profile.list_addons() == []


def test_remove_obsolete_media_account_during_upgrade_and_restore(db, tmp_path):
    import json

    profile = db.list_profiles()[0]
    other = db.add_profile("Remote-only")
    local = db.for_profile(profile.id)
    remote = db.for_profile(other.id)
    token = "obsolete-token-from-version-1-47"
    data = {"folders": ["/mnt/video"], "jellyfin": {"server": "https://media.example",
                                                  "token": token, "user_id": "u"}}
    local.set_setting("local_media", data)
    remote.set_setting("local_media", {**data, "folders": []})
    remote.set_setting("metadata", {"tmdb_key": "user-owned-key"})
    progress = Progress("movie", "xcljf:old", "", 20, 100, False, "2026-11-29")
    local.put_progress(progress)
    addon = "http://127.0.0.1:47231/previous/manifest.json"
    manifest = {"id": "io.github.cjng20u.xcinemalab.local",
                "idPrefixes": ["xcllocal:", "xcljf:"], "name": "Local & Jellyfin",
                "catalogs": [{"id": "jf-movies"}, {"id": "local-movies"}]}
    local.install_addon(addon, json.dumps(manifest))
    local.toggle_addon(next(item.id for item in local.list_addons() if item.url == addon))
    remote.install_addon(addon, json.dumps(manifest))

    with closing(sqlite3.connect(db.path)) as conn, conn:
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) - 1}")
    backup = db.backup(tmp_path / "legacy.sqlite3")

    def check():
        local = db.for_profile(profile.id)
        remote = db.for_profile(other.id)
        assert local.get_setting("local_media") == {"folders": ["/mnt/video"]}
        assert remote.get_setting("local_media") == {"folders": []}
        assert remote.get_setting("metadata") == {"tmdb_key": "user-owned-key"}
        assert local.list_progress() == [progress]
        addons = local.list_addons()
        assert [item.url for item in addons] == [CINEMETA, addon]
        assert not addons[1].enabled
        assert json.loads(addons[1].manifest_json)["catalogs"] == [{"id": "local-movies"}]
        assert [item.url for item in remote.list_addons()] == [CINEMETA]

    db.initialize()
    check()
    assert token.encode() not in db.path.read_bytes()
    db.restore(backup)
    check()
