"""Parse quality badges out of a Stremio stream's free-text name/title/description."""
from __future__ import annotations

import re
from dataclasses import dataclass

RESOLUTIONS = (
    ("4K", 2160, r"\b(?:2160p|4k|uhd)\b"),
    ("1440p", 1440, r"\b1440p\b"),
    ("1080p", 1080, r"\b(?:1080p|1080i|fhd)\b"),
    ("720p", 720, r"\b720p\b"),
    ("480p", 480, r"\b(?:480p|576p)\b"),
    ("SD", 360, r"\b(?:360p|sd|dvdrip|cam|ts)\b"),
)
HDR = (
    ("Dolby Vision", r"\b(?:dolby[ ._-]?vision|dovi|dv)\b"),
    ("HDR10+", r"\bhdr10(?:\+|plus)"),
    ("HDR", r"\bhdr(?:10)?\b"),
)
AUDIO = (
    ("Atmos", r"\batmos\b"),
    # Release names glue the channel count to the codec ("DDP5.1"), so no leading \b.
    ("7.1", r"(?<![0-9.])7[ .]1(?![0-9])"),
    ("5.1", r"(?:(?<![0-9.])5[ .]1(?![0-9])|\b6ch\b)"),
)
CODECS = (
    ("AV1", r"\bav1\b"),
    ("HEVC", r"\b(?:hevc|x265|h[ .]?265)\b"),
)
SIZE = re.compile(r"(\d+(?:[.,]\d+)?)\s*(TB|GB|MB)\b", re.IGNORECASE)
CACHED = re.compile(r"(?:\[(?:RD|AD|PM|DL|TB|ED|OC|PKP)\+\]|⚡|\binstant\b|\bcached\b)",
                    re.IGNORECASE)


@dataclass(frozen=True)
class Badges:
    resolution: str = ""
    height: int = 0
    hdr: str = ""
    audio: tuple[str, ...] = ()
    codec: str = ""
    size: str = ""
    size_bytes: int = 0
    cached: bool = False

    def labels(self) -> list[str]:
        """Badges in display order, empty ones left out."""
        return [label for label in (self.resolution, self.hdr, *self.audio, self.codec,
                                    self.size, "Cached" if self.cached else "") if label]


def _first(patterns: tuple[tuple[str, str], ...], text: str) -> str:
    return next((name for name, pattern in patterns
                 if re.search(pattern, text, re.IGNORECASE)), "")


def parse_badges(text: str, size_bytes: object = None) -> Badges:
    # Treat separators used in release names (Movie.2019.2160p.DV.HEVC) as word breaks.
    clean = re.sub(r"[._]", " ", text)
    resolution, height = next(((name, value) for name, value, pattern in RESOLUTIONS
                               if re.search(pattern, clean, re.IGNORECASE)), ("", 0))
    audio = tuple(name for name, pattern in AUDIO if re.search(pattern, clean, re.IGNORECASE))
    if "7.1" in audio and "5.1" in audio:
        audio = tuple(name for name in audio if name != "5.1")
    size = ""
    count = 0
    if isinstance(size_bytes, int) and not isinstance(size_bytes, bool) and size_bytes > 0:
        count = size_bytes
    else:
        match = SIZE.search(text)
        if match:
            value = float(match.group(1).replace(",", "."))
            unit = match.group(2).upper()
            count = int(value * {"MB": 1024 ** 2, "GB": 1024 ** 3, "TB": 1024 ** 4}[unit])
    if count:
        size = (f"{count / 1024 ** 3:.1f} GB" if count >= 1024 ** 3
                else f"{count / 1024 ** 2:.0f} MB")
    return Badges(resolution, height, _first(HDR, clean), audio, _first(CODECS, clean), size,
                  count, bool(CACHED.search(text)))


def sort_key(position: int, index: int, badges: Badges) -> tuple[int, int, int]:
    """Addon order first, then higher resolution, then the addon's own order."""
    return (position, -badges.height, index)
