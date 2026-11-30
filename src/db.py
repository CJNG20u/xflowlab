"""SQLite storage. Capture a ProfileData handle before scheduling profile work."""
from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import astuple, dataclass, field
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import RLock

from .theme import LEGACY_PROFILE_COLORS

CINEMETA = "https://v3-cinemeta.strem.io/manifest.json"

MIGRATIONS = ((
    """CREATE TABLE profiles (
        id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, color TEXT NOT NULL,
        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""",
    """CREATE TABLE addons (
        id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL REFERENCES profiles ON DELETE CASCADE,
        url TEXT NOT NULL, manifest_json TEXT, position INTEGER NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1, UNIQUE (profile_id, url)
    )""",
    """CREATE TABLE progress (
        profile_id INTEGER NOT NULL REFERENCES profiles ON DELETE CASCADE,
        type TEXT NOT NULL, meta_id TEXT NOT NULL, video_id TEXT NOT NULL DEFAULT '',
        position_s REAL NOT NULL, duration_s REAL NOT NULL, watched INTEGER NOT NULL,
        updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (profile_id, type, meta_id, video_id)
    )""",
    """CREATE TABLE library (
        profile_id INTEGER NOT NULL REFERENCES profiles ON DELETE CASCADE,
        type TEXT NOT NULL, meta_id TEXT NOT NULL, meta_json TEXT NOT NULL,
        added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (profile_id, type, meta_id)
    )""",
    """CREATE TABLE settings (
        profile_id INTEGER NOT NULL REFERENCES profiles ON DELETE CASCADE,
        key TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY (profile_id, key)
    )""",
    """CREATE TABLE trakt_auth (
        profile_id INTEGER PRIMARY KEY REFERENCES profiles ON DELETE CASCADE,
        access_token TEXT NOT NULL, refresh_token TEXT NOT NULL, expires_at INTEGER NOT NULL,
        username TEXT NOT NULL
    )""",
), (
    """CREATE TABLE media_collections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL REFERENCES profiles ON DELETE CASCADE,
        name TEXT NOT NULL,
        name_key TEXT NOT NULL,
        favorite INTEGER NOT NULL DEFAULT 0 CHECK (favorite IN (0, 1)),
        UNIQUE (profile_id, id),
        UNIQUE (profile_id, name_key)
    )""",
    """CREATE UNIQUE INDEX media_collections_one_favorites
       ON media_collections(profile_id) WHERE favorite = 1""",
    """INSERT INTO media_collections (profile_id, name, name_key, favorite)
       SELECT id, 'Favorites', 'favorites', 1 FROM profiles""",
    """CREATE TABLE media_collection_items (
        profile_id INTEGER NOT NULL,
        collection_id INTEGER NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('movie', 'series')),
        meta_id TEXT NOT NULL,
        meta_json TEXT NOT NULL,
        added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        PRIMARY KEY (profile_id, collection_id, type, meta_id),
        FOREIGN KEY (profile_id, collection_id)
            REFERENCES media_collections(profile_id, id) ON DELETE CASCADE
    )""",
    """CREATE INDEX media_collection_items_title
       ON media_collection_items(profile_id, type, meta_id)""",
), (
    "ALTER TABLE profiles ADD COLUMN avatar TEXT NOT NULL DEFAULT ''",
), (
    "CREATE INDEX progress_recent ON progress(profile_id, updated_at DESC, type, meta_id, video_id)",
), (
    # Remove obsolete account data when opening a live database or restoring an old backup.
    "PRAGMA secure_delete = ON",
    """UPDATE settings SET value = json_remove(value, '$.jellyfin')
       WHERE key = 'local_media'
         AND CASE WHEN json_valid(value) THEN json_type(value, '$.jellyfin') END IS NOT NULL""",
    """DELETE FROM addons
       WHERE CASE WHEN json_valid(manifest_json)
                  THEN json_extract(manifest_json, '$.id') END = 'io.github.cjng20u.xcinemalab.local'
         AND NOT EXISTS (
           SELECT 1 FROM settings WHERE settings.profile_id = addons.profile_id
             AND key = 'local_media'
             AND CASE WHEN json_valid(value) THEN json_array_length(value, '$.folders') END > 0
         )""",
    """UPDATE addons SET manifest_json = json_set(
           manifest_json, '$.name', 'Local media', '$.description', 'Your own video files',
           '$.idPrefixes', json_array('xcllocal:'), '$.catalogs',
           json((SELECT json_group_array(json(value))
                 FROM json_each(manifest_json, '$.catalogs')
                 WHERE CASE WHEN type = 'object' THEN json_extract(value, '$.id') END
                       IN ('local-movies', 'local-series'))))
       WHERE CASE WHEN json_valid(manifest_json)
                  THEN json_extract(manifest_json, '$.id') END = 'io.github.cjng20u.xcinemalab.local'""",
))


@dataclass(frozen=True)
class Profile:
    id: int
    name: str
    color: str
    created_at: str
    avatar: str = ""


@dataclass(frozen=True)
class Addon:
    id: int
    url: str
    manifest_json: str | None
    position: int
    enabled: bool


@dataclass(frozen=True)
class Progress:
    type: str
    meta_id: str
    video_id: str
    position_s: float
    duration_s: float
    watched: bool
    updated_at: str


@dataclass(frozen=True)
class LibraryItem:
    type: str
    meta_id: str
    meta_json: str
    added_at: str


@dataclass(frozen=True)
class MediaCollection:
    id: int
    name: str
    favorite: bool


@dataclass(frozen=True)
class TraktAuth:
    access_token: str = field(repr=False)
    refresh_token: str = field(repr=False)
    expires_at: int
    username: str


def default_path() -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "xcinemalab" / "xcinemalab.sqlite3"


def migrate(conn: sqlite3.Connection) -> None:
    # The owner holds a write transaction so schema and version commit together.
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= len(MIGRATIONS):
        raise ValueError(f"Unsupported database version {version}")
    for number, migration in enumerate(MIGRATIONS[version:], start=version + 1):
        for statement in migration:
            conn.execute(statement)
        conn.execute(f"PRAGMA user_version = {number}")


class Database:
    def __init__(self, path: Path | None = None) -> None:
        self.path = default_path() if path is None else Path(path)
        self.backup_path = self.path.with_name("xcinemalab-backup.sqlite3")
        self._lock = RLock()
        self._generation = 0

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with self._lock, closing(sqlite3.connect(self.path)) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            yield conn

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._open() as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def initialize(self) -> list[Profile]:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        try:  # older installs created the file with the default 644; it holds Trakt tokens
            self.path.chmod(0o600)
        except OSError:
            pass
        with self._transaction() as conn:
            migrate(conn)
            if not self._profiles(conn):
                self._add_profile(conn, "Default")
            return self._profiles(conn)

    @staticmethod
    def _profiles(conn: sqlite3.Connection) -> list[Profile]:
        return [Profile(*row) for row in conn.execute(
            "SELECT id, name, color, created_at, avatar FROM profiles ORDER BY id"
        )]

    def list_profiles(self) -> list[Profile]:
        with self._open() as conn:
            return self._profiles(conn)

    @staticmethod
    def _add_profile(conn: sqlite3.Connection, name: str) -> Profile:
        count = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        row = conn.execute(
            "INSERT INTO profiles (name, color) VALUES (?, ?) RETURNING id, name, color, created_at",
            (name, LEGACY_PROFILE_COLORS[count % len(LEGACY_PROFILE_COLORS)]),
        ).fetchone()
        conn.execute("INSERT INTO addons (profile_id, url, position) VALUES (?, ?, 0)",
                     (row[0], CINEMETA))
        conn.execute("INSERT INTO media_collections (profile_id, name, name_key, favorite) "
                     "VALUES (?, 'Favorites', 'favorites', 1)", (row[0],))
        return Profile(*row)

    @staticmethod
    def _name(name: str) -> str:
        name = name.strip()
        if not name:
            raise ValueError("Enter a profile name.")
        return name

    def add_profile(self, name: str) -> Profile:
        with self._transaction() as conn:
            return self._add_profile(conn, self._name(name))

    def set_profile_color(self, profile_id: int, color: str) -> None:
        with self._transaction() as conn:
            if not conn.execute("UPDATE profiles SET color = ? WHERE id = ?",
                                (color, profile_id)).rowcount:
                raise ValueError("Profile no longer exists.")

    def set_profile_avatar(self, profile_id: int, value: str) -> None:
        with self._transaction() as conn:
            if not conn.execute("UPDATE profiles SET avatar = ? WHERE id = ?",
                                (value, profile_id)).rowcount:
                raise ValueError("Profile no longer exists.")

    def rename_profile(self, profile_id: int, name: str) -> None:
        with self._transaction() as conn:
            if not conn.execute("UPDATE profiles SET name = ? WHERE id = ?",
                                (self._name(name), profile_id)).rowcount:
                raise ValueError("Profile no longer exists.")

    def delete_profile(self, profile_id: int) -> None:
        with self._transaction() as conn:
            if len(self._profiles(conn)) <= 1:
                raise ValueError("Keep at least one profile.")
            conn.execute("DELETE FROM profiles WHERE id = ?", (profile_id,))

    def for_profile(self, profile_id: int) -> ProfileData:
        with self._lock:
            return ProfileData(self, profile_id, self._generation)

    @staticmethod
    def _snapshot(source: sqlite3.Connection, destination: sqlite3.Connection) -> None:
        source.backup(destination)
        destination.execute("PRAGMA journal_mode = DELETE")

    def backup(self, destination: Path | None = None) -> Path:
        destination = self.backup_path if destination is None else Path(destination)
        if destination.resolve() == self.path.resolve():
            raise ValueError("Choose a different backup path.")
        with self._lock, NamedTemporaryFile(dir=destination.parent, delete=False) as temp:
            staged = Path(temp.name)
            try:
                with self._open() as source, closing(sqlite3.connect(staged)) as target:
                    self._snapshot(source, target)
                staged.replace(destination)
                destination.chmod(0o600)
            finally:
                staged.unlink(missing_ok=True)
        return destination

    def restore(self, source: Path | None = None) -> list[Profile]:
        source = self.backup_path if source is None else Path(source)
        if source.resolve() == self.path.resolve():
            raise ValueError("Choose a different restore path.")
        with self._lock, closing(sqlite3.connect(":memory:")) as staged:
            with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as backup:
                self._snapshot(backup, staged)
            with staged:
                staged.execute("PRAGMA trusted_schema = OFF")
                if staged.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise ValueError("The backup failed its integrity check.")
                if not staged.execute("PRAGMA user_version").fetchone()[0]:
                    raise ValueError("This file is not an xCinemaLab backup.")
                staged.execute("BEGIN IMMEDIATE")
                migrate(staged)
                schema = "SELECT type, name, sql FROM sqlite_master ORDER BY name"
                with closing(sqlite3.connect(":memory:")) as expected:
                    migrate(expected)
                    if staged.execute(schema).fetchall() != expected.execute(schema).fetchall():
                        raise ValueError("The backup has an unexpected database schema.")
                if staged.execute("PRAGMA foreign_key_check").fetchone():
                    raise ValueError("The backup contains invalid profile references.")
                profiles = self._profiles(staged)
                if not profiles:
                    raise ValueError("The backup contains no profiles.")
            # Keep what we're about to replace, so a wrong restore can itself be undone.
            self.backup(self.path.with_name("xcinemalab-before-restore.sqlite3"))
            with self._open() as live:
                staged.backup(live)
            self._generation += 1
            return profiles


@dataclass(frozen=True)
class ProfileData:
    _database: Database
    profile_id: int
    _generation: int

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        connection = self._database._transaction if write else self._database._open
        with connection() as conn, conn:
            if self._generation != self._database._generation:
                raise ValueError("The database was restored. Select a profile again.")
            yield conn

    def _query(self, sql: str, *params: object) -> list[tuple]:
        with self._connection() as conn:
            return conn.execute(sql, (self.profile_id, *params)).fetchall()

    def list_addons(self) -> list[Addon]:
        rows = self._query(
            "SELECT id, url, manifest_json, position, enabled FROM addons "
            "WHERE profile_id = ? ORDER BY position, id"
        )
        return [Addon(id_, url, manifest, position, bool(enabled))
                for id_, url, manifest, position, enabled in rows]

    def put_addon(self, url: str, manifest_json: str | None, position: int,
                  enabled: bool = True) -> None:
        self._query("""
            INSERT INTO addons (profile_id, url, manifest_json, position, enabled)
            VALUES (?, ?, ?, ?, ?) ON CONFLICT (profile_id, url) DO UPDATE SET
            manifest_json = excluded.manifest_json, position = excluded.position,
            enabled = excluded.enabled
        """, url, manifest_json, position, enabled)

    def install_addon(self, url: str, manifest_json: str) -> None:
        self._query("""
            INSERT INTO addons (profile_id, url, manifest_json, position)
            SELECT ?1, ?2, ?3, COALESCE(MAX(position) + 1, 0)
            FROM addons WHERE profile_id = ?1
            ON CONFLICT (profile_id, url) DO UPDATE SET manifest_json = excluded.manifest_json
        """, url, manifest_json)

    def update_addon_manifest(self, addon: Addon, manifest_json: str) -> None:
        self._query("""
            UPDATE addons SET manifest_json = ?2 WHERE profile_id = ?1
            AND id = ?3 AND url = ?4 AND manifest_json IS ?5
        """, manifest_json, addon.id, addon.url, addon.manifest_json)

    def toggle_addon(self, addon_id: int) -> None:
        self._query("UPDATE addons SET enabled = NOT enabled WHERE profile_id = ? AND id = ?",
                    addon_id)

    def move_addon(self, addon_id: int, offset: int) -> None:
        with self._connection(write=True) as conn:
            ids = [row[0] for row in conn.execute(
                "SELECT id FROM addons WHERE profile_id = ? ORDER BY position, id",
                (self.profile_id,),
            )]
            if addon_id not in ids:
                return
            index = ids.index(addon_id)
            target = index + offset
            if 0 <= target < len(ids):
                ids.insert(target, ids.pop(index))
                conn.executemany(
                    "UPDATE addons SET position = ? WHERE id = ?",
                    enumerate(ids),
                )

    def replace_addon(self, old_url: str, new_url: str, manifest_json: str) -> None:
        """Change an addon's link in place, keeping its position and enabled state."""
        with self._connection(write=True) as conn:
            exists = conn.execute("SELECT 1 FROM addons WHERE profile_id = ? AND url = ?",
                                  (self.profile_id, new_url)).fetchone()
            if exists and new_url != old_url:
                conn.execute("DELETE FROM addons WHERE profile_id = ? AND url = ?",
                             (self.profile_id, old_url))
                conn.execute("UPDATE addons SET manifest_json = ? WHERE profile_id = ? AND url = ?",
                             (manifest_json, self.profile_id, new_url))
            else:
                conn.execute("UPDATE addons SET url = ?, manifest_json = ? "
                             "WHERE profile_id = ? AND url = ?",
                             (new_url, manifest_json, self.profile_id, old_url))

    def delete_all_addons(self) -> None:
        self._query("DELETE FROM addons WHERE profile_id = ?")

    def delete_addon(self, url: str) -> None:
        self._query("DELETE FROM addons WHERE profile_id = ? AND url = ?", url)

    def list_progress(self) -> list[Progress]:
        rows = self._query(
            "SELECT type, meta_id, video_id, position_s, duration_s, watched, updated_at "
            "FROM progress WHERE profile_id = ? ORDER BY updated_at DESC, type, meta_id, video_id"
        )
        return [Progress(type_, meta, video, pos, duration, bool(watched), updated)
                for type_, meta, video, pos, duration, watched, updated in rows]

    def put_progress(self, progress: Progress) -> None:
        self._query("""
            INSERT INTO progress
            (profile_id, type, meta_id, video_id, position_s, duration_s, watched, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (profile_id, type, meta_id, video_id) DO UPDATE SET
            position_s = excluded.position_s, duration_s = excluded.duration_s,
            watched = excluded.watched, updated_at = excluded.updated_at
        """, *astuple(progress))

    def delete_progress(self, type_: str, meta_id: str, video_id: str = "") -> None:
        self._query("DELETE FROM progress WHERE profile_id = ? AND type = ? "
                    "AND meta_id = ? AND video_id = ?", type_, meta_id, video_id)

    def list_library(self) -> list[LibraryItem]:
        return [LibraryItem(*row) for row in self._query(
            "SELECT type, meta_id, meta_json, added_at FROM library "
            "WHERE profile_id = ? ORDER BY added_at DESC, rowid DESC"
        )]

    def put_library(self, type_: str, meta_id: str, meta_json: str) -> None:
        self._query("""
            INSERT INTO library (profile_id, type, meta_id, meta_json) VALUES (?, ?, ?, ?)
            ON CONFLICT (profile_id, type, meta_id) DO UPDATE SET meta_json = excluded.meta_json
        """, type_, meta_id, meta_json)

    def delete_library(self, type_: str, meta_id: str) -> None:
        self._query("DELETE FROM library WHERE profile_id = ? AND type = ? AND meta_id = ?",
                    type_, meta_id)

    def list_collections(self) -> list[MediaCollection]:
        return [MediaCollection(id_, name, bool(favorite)) for id_, name, favorite in self._query(
            "SELECT id, name, favorite FROM media_collections WHERE profile_id = ? "
            "ORDER BY favorite DESC, name_key, id"
        )]

    @staticmethod
    def collection_name(name: str) -> str:
        name = name.strip()
        if not 1 <= len(name) <= 40:
            raise ValueError("Enter a collection name of 1 to 40 characters.")
        if name.casefold() == "favorites":
            raise ValueError("Favorites is reserved.")
        return name

    def create_collection(self, name: str) -> MediaCollection:
        name = self.collection_name(name)
        rows = self._query("""
            INSERT INTO media_collections (profile_id, name, name_key) VALUES (?, ?, ?)
            ON CONFLICT (profile_id, name_key) DO NOTHING RETURNING id
        """, name, name.casefold())
        if not rows:
            raise ValueError("A collection with that name already exists.")
        return MediaCollection(rows[0][0], name, False)

    def rename_collection(self, collection_id: int, name: str) -> MediaCollection:
        name = self.collection_name(name)
        try:
            rows = self._query("""
                UPDATE media_collections SET name = ?2, name_key = ?3
                WHERE profile_id = ?1 AND id = ?4 AND favorite = 0 RETURNING id
            """, name, name.casefold(), collection_id)
        except sqlite3.IntegrityError:
            raise ValueError("A collection with that name already exists.") from None
        if not rows:
            raise ValueError("That collection is unavailable.")
        return MediaCollection(collection_id, name, False)

    def delete_collection(self, collection_id: int) -> None:
        rows = self._query("""
            DELETE FROM media_collections WHERE profile_id = ? AND id = ? AND favorite = 0
            RETURNING id
        """, collection_id)
        if not rows:
            raise ValueError("That collection is unavailable.")

    def list_collection_items(self, collection_id: int) -> list[LibraryItem]:
        return [LibraryItem(*row) for row in self._query(
            "SELECT type, meta_id, meta_json, added_at FROM media_collection_items "
            "WHERE profile_id = ? AND collection_id = ? ORDER BY added_at DESC, rowid DESC",
            collection_id,
        )]

    def title_collections(self, type_: str, meta_id: str) -> set[int]:
        return {row[0] for row in self._query(
            "SELECT collection_id FROM media_collection_items "
            "WHERE profile_id = ? AND type = ? AND meta_id = ?", type_, meta_id,
        )}

    def put_collection_item(self, collection_id: int, type_: str, meta_id: str,
                            meta_json: str) -> None:
        try:
            self._query("""
                INSERT INTO media_collection_items
                (profile_id, collection_id, type, meta_id, meta_json) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (profile_id, collection_id, type, meta_id)
                DO UPDATE SET meta_json = excluded.meta_json
            """, collection_id, type_, meta_id, meta_json)
        except sqlite3.IntegrityError:
            raise ValueError("Could not add this title to the collection.") from None

    def delete_collection_item(self, collection_id: int, type_: str, meta_id: str) -> None:
        self._query("""
            DELETE FROM media_collection_items
            WHERE profile_id = ? AND collection_id = ? AND type = ? AND meta_id = ?
        """, collection_id, type_, meta_id)

    def get_setting(self, key: str, default: object = None) -> object:
        rows = self._query("SELECT value FROM settings WHERE profile_id = ? AND key = ?", key)
        return json.loads(rows[0][0]) if rows else default

    def get_settings(self, keys: tuple[str, ...]) -> dict[str, object]:
        if not keys:
            return {}
        positions = ", ".join("?" for _ in keys)
        rows = self._query(f"SELECT key, value FROM settings WHERE profile_id = ? "
                           f"AND key IN ({positions})", *keys)
        return {key: json.loads(value) for key, value in rows}

    def set_setting(self, key: str, value: object) -> None:
        self._query("""
            INSERT INTO settings (profile_id, key, value) VALUES (?, ?, ?)
            ON CONFLICT (profile_id, key) DO UPDATE SET value = excluded.value
        """, key, json.dumps(value))

    def set_settings(self, values: dict[str, object], *, checked_key: str = "",
                     expected: object = None) -> bool:
        """Write a set of settings together, optionally after checking an account value."""
        with self._connection(write=True) as conn:
            if checked_key:
                row = conn.execute(
                    "SELECT value FROM settings WHERE profile_id = ? AND key = ?",
                    (self.profile_id, checked_key),
                ).fetchone()
                if (json.loads(row[0]) if row else None) != expected:
                    return False
            conn.executemany("""
                INSERT INTO settings (profile_id, key, value) VALUES (?, ?, ?)
                ON CONFLICT (profile_id, key) DO UPDATE SET value = excluded.value
            """, ((self.profile_id, key, json.dumps(value)) for key, value in values.items()))
            return True

    def clear_trakt(self, keys: tuple[str, ...],
                    replacement: tuple[str, object] | None = None) -> None:
        with self._connection(write=True) as conn:
            conn.execute("DELETE FROM trakt_auth WHERE profile_id = ?", (self.profile_id,))
            conn.executemany("DELETE FROM settings WHERE profile_id = ? AND key = ?",
                             ((self.profile_id, key) for key in keys))

            if replacement is not None:
                key, value = replacement
                conn.execute("INSERT INTO settings (profile_id, key, value) VALUES (?, ?, ?)",
                             (self.profile_id, key, json.dumps(value)))

    def get_trakt_auth(self) -> TraktAuth | None:
        rows = self._query(
            "SELECT access_token, refresh_token, expires_at, username "
            "FROM trakt_auth WHERE profile_id = ?"
        )
        return TraktAuth(*rows[0]) if rows else None

    def replace_trakt_auth(self, expected: TraktAuth, updated: TraktAuth) -> bool:
        """Apply a token refresh only while the original sign-in is still current."""
        return bool(self._query("""
            UPDATE trakt_auth SET access_token = ?2, refresh_token = ?3, expires_at = ?4, username = ?5
            WHERE profile_id = ?1 AND access_token = ?6 AND refresh_token = ?7
            RETURNING profile_id
        """, *astuple(updated), expected.access_token, expected.refresh_token))

    def set_trakt_auth(self, auth: TraktAuth | None) -> None:
        if auth is None:
            self._query("DELETE FROM trakt_auth WHERE profile_id = ?")
        else:
            self._query("""
                INSERT INTO trakt_auth (profile_id, access_token, refresh_token, expires_at, username)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT (profile_id) DO UPDATE SET
                access_token = excluded.access_token, refresh_token = excluded.refresh_token,
                expires_at = excluded.expires_at, username = excluded.username
            """, *astuple(auth))
