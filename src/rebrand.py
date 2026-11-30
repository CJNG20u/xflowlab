"""One-time move of xCinemaLab data to the xFlowLab locations (M64 rebrand).

Before 1.62.0 the app kept its database, caches and log under ``xcinemalab`` folders.
On the first start after the upgrade each folder is renamed to ``xflowlab`` (only when
the new folder doesn't exist yet), and files inside named ``xcinemalab*`` (database,
backups) get the new prefix. Profiles, addons, settings, progress and caches carry over.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from pathlib import Path

OLD = "xcinemalab"
NEW = "xflowlab"

log = logging.getLogger(__name__)


def roots(environ: Mapping[str, str] | None = None) -> list[Path]:
    env = os.environ if environ is None else environ
    home = Path(env.get("HOME") or Path.home())
    return [Path(env.get("XDG_DATA_HOME") or home / ".local/share"),
            Path(env.get("XDG_CACHE_HOME") or home / ".cache"),
            Path(env.get("XDG_STATE_HOME") or home / ".local/state")]


def migrate(environ: Mapping[str, str] | None = None) -> list[Path]:
    """Rename old folders and files; returns the folders that were moved. Never raises."""
    moved: list[Path] = []
    for root in roots(environ):
        old, new = root / OLD, root / NEW
        try:
            if not old.is_dir() or new.exists() or old.is_symlink():
                continue
            old.rename(new)
            for path in sorted(new.iterdir()):
                if path.name.startswith(OLD) and path.is_file():
                    target = path.with_name(NEW + path.name[len(OLD):])
                    if not target.exists():
                        path.rename(target)
            moved.append(new)
        except OSError as error:
            log.warning("Could not move %s to %s: %s", old, new, error)
    return moved
