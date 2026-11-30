"""Offline queue for Trakt history changes, and the last sync status (pure logic).

A watched / unwatched mark that can't reach Trakt is kept per profile (``trakt_queue``) and sent
again before the next sync. The newest change for the same episode replaces older ones (so
watched → unwatched never sends both), and an entry is dropped after ``MAX_ATTEMPTS`` failures.
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from .db import Progress

QUEUE_SETTING = "trakt_queue"
STATUS_SETTING = "trakt_status"  # {"last_ok": iso, "error": str}
MAX_ATTEMPTS = 10
LIMIT = 500
KINDS = ("watched", "unwatched")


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
                                "attempts": int(entry.get("attempts", 0))})
        except (KeyError, TypeError, ValueError):
            continue
    return entries


def add(stored: object, kind: str, item: Progress) -> list[dict[str, Any]]:
    entries = [entry for entry in load(stored)
               if _key(entry) != (item.type, item.meta_id, item.video_id)]
    entries.append({"kind": kind, "item": asdict(item), "attempts": 0})
    return entries[-LIMIT:]


def progress(entry: dict[str, Any]) -> Progress:
    return Progress(**entry["item"])


def failed(entries: list[dict[str, Any]], entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Count a failed attempt; give up on an entry after MAX_ATTEMPTS."""
    updated = []
    for current in entries:
        if current is entry:
            current = {**current, "attempts": current["attempts"] + 1}
            if current["attempts"] >= MAX_ATTEMPTS:
                continue
        updated.append(current)
    return updated
