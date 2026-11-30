"""Update check against GitHub Releases. Read-only: it never downloads or installs anything.

``GET https://api.github.com/repos/CJNG20u/xlab-cinema/releases/latest`` (public, no key) →
``tag_name``, ``body`` (release notes), ``html_url``. Updating stays a normal ``dnf install`` the
user runs with their own password.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import requests

LATEST_URL = "https://api.github.com/repos/CJNG20u/xlab-cinema/releases/latest"
INSTALL_COMMAND = ("sudo dnf install -y https://github.com/CJNG20u/xlab-cinema/releases/"
                   "latest/download/xcinemalab.noarch.rpm")
SETTING = "update_check"  # {"auto": bool, "last": unix time}
DAY = 24 * 3600


def parse_version(value: object) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+(?:\.\d+){0,3})", str(value or "").strip())
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def newer(candidate: object, installed: str) -> bool:
    latest, current = parse_version(candidate), parse_version(installed)
    if latest is None or current is None:
        return False
    width = max(len(latest), len(current))
    return latest + (0,) * (width - len(latest)) > current + (0,) * (width - len(current))


@dataclass(frozen=True)
class Release:
    version: str
    notes: str
    url: str


def parse_release(data: Any) -> Release | None:
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = data.get("tag_name")
    if parse_version(tag) is None:
        return None
    notes = data.get("body") if isinstance(data.get("body"), str) else ""
    url = data.get("html_url") if isinstance(data.get("html_url"), str) else ""
    return Release(str(tag).lstrip("v"), notes.strip()[:6000], url)


def latest(session: requests.Session | None = None, timeout: float = 10) -> Release | None:
    """The newest published release, or None. Raises requests errors on network failure."""
    owned = session is None
    session = session or requests.Session()
    try:
        response = session.get(LATEST_URL, timeout=timeout,
                               headers={"Accept": "application/vnd.github+json"})
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return parse_release(response.json())
    finally:
        if owned:
            session.close()


def due(stored: object, now: float) -> bool:
    """Automatic checks: on by default, at most once a day."""
    data = stored if isinstance(stored, dict) else {}
    if data.get("auto", True) is False:
        return False
    last = data.get("last")
    return not isinstance(last, (int, float)) or now - last >= DAY
