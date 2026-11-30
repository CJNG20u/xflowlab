"""Offline queue for Trakt history changes, and the last sync status (pure logic).

A watched / unwatched mark that can't reach Trakt is kept per profile (``trakt_queue``) and sent
again before the next sync. The newest change for the same episode replaces older ones (so
watched → unwatched never sends both), and an entry is dropped after ``MAX_ATTEMPTS`` failures.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime, timezone
from time import time
from typing import Any

from .db import ProfileData, Progress

QUEUE_SETTING = "trakt_queue"
STATUS_SETTING = "trakt_status"  # {"last_ok": iso, "error": str}
MAX_ATTEMPTS = 10
LIMIT = 500
KINDS = ("watched", "unwatched")
RETRY_MAX = 3600


def updated(item: Progress) -> float:
    try:
        stamp = datetime.fromisoformat(item.updated_at.replace("Z", "+00:00"))
        return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()
    except (AttributeError, ValueError, OverflowError):
        return 0


def record(snapshot: object, item: Progress) -> Progress | None:
    rows = snapshot.get("progress") if isinstance(snapshot, dict) else None
    identity = item.type, item.meta_id, item.video_id
    for row in rows if isinstance(rows, list) else ():
        try:
            existing = Progress(**row)
        except TypeError:
            continue
        if (existing.type, existing.meta_id, existing.video_id) == identity:
            return existing
    return None


def record_delivery(snapshot: object, item: Progress) -> dict[str, object]:
    data = dict(snapshot) if isinstance(snapshot, dict) else {}
    rows = data.get("progress")
    identity = item.type, item.meta_id, item.video_id
    progress = [row for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict) and
                (row.get("type"), row.get("meta_id"), row.get("video_id")) != identity]
    return {**data, "progress": [*progress, asdict(item)]}


def _key(entry: dict[str, Any]) -> tuple[str, str, str]:
    item = entry["item"]
    return item["type"], item["meta_id"], item["video_id"]


def load(stored: object) -> list[dict[str, Any]]:
    entries = []
    for entry in stored if isinstance(stored, list) else []:
        try:
            if entry["kind"] in KINDS:
                Progress(**entry["item"])
                entries.append({"kind": entry["kind"], "item": dict(entry["item"]),
                                "attempts": max(0, int(entry.get("attempts", 0))),
                                "retry_at": float(entry.get("retry_at", 0))})
        except (KeyError, TypeError, ValueError):
            continue
    return entries


def add(stored: object, kind: str, item: Progress) -> list[dict[str, Any]]:
    entries = load(stored)
    key = item.type, item.meta_id, item.video_id
    if any(_key(entry) == key and updated(progress(entry)) > updated(item) for entry in entries):
        return entries
    entries = [entry for entry in entries if _key(entry) != key]
    entries.append({"kind": kind, "item": asdict(item), "attempts": 0})
    return entries[-LIMIT:]


def progress(entry: dict[str, Any]) -> Progress:
    return Progress(**entry["item"])


def failed(entries: list[dict[str, Any]], entry: dict[str, Any], *,
           now: float = 0) -> list[dict[str, Any]]:
    """Count a failed attempt; give up on an entry after MAX_ATTEMPTS."""
    updated = []
    for current in entries:
        if current is entry:
            current = {**current, "attempts": current["attempts"] + 1}
            if current["attempts"] >= MAX_ATTEMPTS:
                continue
            if now:
                current["retry_at"] = now + min(RETRY_MAX, 30 * 2 ** current["attempts"])
        updated.append(current)
    return updated


def drain(profile: ProfileData, key: str, send: Callable[[Progress, bool], object],
          errors: type[Exception], *, now: float | None = None,
          persist: Callable[[list[dict[str, Any]]], bool] | None = None) -> tuple[int, int]:
    """Checkpoint each accepted mark before attempting the next queued request."""
    entries = load(profile.get_setting(key))
    sent = 0

    def save(entries: list[dict[str, Any]]) -> bool:
        if persist is not None:
            return persist(entries)
        profile.set_setting(key, entries)
        return True

    now = time() if now is None else now
    for entry in list(entries):
        if entry["retry_at"] > now:
            continue
        try:
            send(progress(entry), entry["kind"] == "unwatched")
        except errors:
            entries = failed(entries, entry, now=now)
            save(entries)
            break
        entries.remove(entry)
        if not save(entries):
            break
        sent += 1
    return sent, len(entries)
