"""Profile PINs, kids profiles and content-rating limits (pure logic).

Stored per profile as ``profile_lock``:
``{"pin": "scrypt$<salt hex>$<hash hex>", "limit": "Off"|"7"|"10"|"13"|"16", "unrated": "Allow"|"Block",
"settings_locked": bool}``. PINs are 4–8 digits, hashed with salted scrypt; the PIN itself is
never stored or logged.

Ratings come only from what the addon sends (``certification`` / ``mpaa``). A title without a
rating is "unrated", and the profile decides whether unrated titles are allowed — nothing is
guessed. Enforcement happens where titles enter the UI (catalog rows, Search, Discover) and again
at Details and playback, so a title that slips in through another path still can't play.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from dataclasses import asdict, dataclass
from typing import Any

SETTING = "profile_lock"
LIMITS = ("Off", "7", "10", "13", "16")  # highest allowed age
LIMIT_LABELS = {"Off": "No limit", "7": "Kids (up to 7)", "10": "Up to 10",
                "13": "Teens (up to 13)", "16": "Up to 16"}
UNRATED = ("Allow", "Block")
# US film and TV ratings, plus common international age labels, → minimum age.
AGES = {
    "G": 0, "TV-Y": 0, "TV-G": 0, "U": 0, "ALL": 0, "0": 0, "FSK 0": 0,
    "TV-Y7": 7, "TV-Y7-FV": 7, "6": 6, "FSK 6": 6, "7": 7,
    "PG": 10, "TV-PG": 10, "10": 10, "12": 12, "12A": 12, "FSK 12": 12,
    "PG-13": 13, "TV-14": 14, "13": 13, "14": 14, "15": 15,
    "R": 17, "16": 16, "FSK 16": 16, "17": 17,
    "NC-17": 18, "TV-MA": 18, "18": 18, "FSK 18": 18, "X": 18,
}


def rating(meta: dict[str, Any]) -> str:
    for key in ("certification", "mpaa", "contentRating"):
        value = meta.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def age(label: str) -> int | None:
    text = re.sub(r"\s+", " ", label.strip().upper())
    text = re.sub(r"^RATED ", "", text)
    if text in AGES:
        return AGES[text]
    match = re.fullmatch(r"(\d{1,2})\+?", text)
    return int(match.group(1)) if match else None


def hash_pin(pin: str, salt: bytes | None = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def check_pin(pin: str, stored: str) -> bool:
    try:
        scheme, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = bytes.fromhex(digest)
        actual = hashlib.scrypt(pin.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1,
                                dklen=len(expected))
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def valid_pin(pin: str) -> bool:
    return bool(re.fullmatch(r"\d{4,8}", pin))


@dataclass(frozen=True)
class Lock:
    pin: str = ""  # scrypt hash, "" = no PIN
    limit: str = "Off"
    unrated: str = "Allow"
    settings_locked: bool = False  # Settings need the PIN too

    @classmethod
    def load(cls, stored: object) -> Lock:
        data = stored if isinstance(stored, dict) else {}
        pin = data.get("pin")
        return cls(pin if isinstance(pin, str) and pin.startswith("scrypt$") else "",
                   data.get("limit") if data.get("limit") in LIMITS else "Off",
                   data.get("unrated") if data.get("unrated") in UNRATED else "Allow",
                   data.get("settings_locked") is True and bool(pin))

    def dump(self) -> dict[str, object]:
        return asdict(self)

    @property
    def kids(self) -> bool:
        return self.limit != "Off"


def allowed(meta: dict[str, Any], lock: Lock) -> bool:
    if lock.limit == "Off":
        return True
    label = rating(meta)
    years = age(label) if label else None
    if years is None:
        return lock.unrated == "Allow"
    return years <= int(lock.limit)


# The rules of the active profile, set by the window on every profile switch (like
# ``layout.current``), so views can filter what they show without extra plumbing.
current = Lock()


def set_current(lock: Lock) -> None:
    global current
    current = lock


def visible(meta: dict[str, Any]) -> bool:
    return allowed(meta, current)
