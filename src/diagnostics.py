"""Diagnostics: the playback info overlay text, system facts and a sanitized export.

Everything here reports what libmpv / the system actually say. HDR is reported from the video's
transfer function (mpv ``video-params/gamma``), not from a stream's badge, and says nothing about
what the TV receives.
"""
from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from urllib.parse import urlsplit

from .playback_logic import format_time

URL = re.compile(r"\b(?:https?|stremio)://[^\s\"'<>]+", re.IGNORECASE)
SECRET = re.compile(
    r"(?i)\b(access_token|refresh_token|api[_-]?key|apikey|token|password|secret|authorization"
    r"|x-emby-token|x-mediabrowser-token|client[_-]key|client_secret)"
    r"(\s*[=:]\s*|\"\s*:\s*\")(?:(?:Bearer|Basic)\s+)?[^\s\"&,;]+")
LONG_TOKEN = re.compile(r"\b[A-Za-z0-9_-]{32,}\b")


def sanitize(text: str) -> str:
    """Remove what could identify accounts: URLs shrink to their host, secrets are masked."""
    def host(match: re.Match[str]) -> str:
        try:
            name = urlsplit(match.group(0).replace("stremio://", "https://", 1)).hostname
        except ValueError:
            name = None
        return f"<{name or 'link'}>"

    text = URL.sub(host, text)
    text = SECRET.sub(lambda match: f"{match.group(1)}{match.group(2)}<hidden>", text)
    return LONG_TOKEN.sub("<hidden>", text)


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def hdr_format(info: Mapping[str, Any]) -> str:
    gamma = str(info.get("gamma") or "").lower()
    if gamma == "pq":
        return "HDR (PQ: HDR10 / Dolby Vision base layer)"
    if gamma == "hlg":
        return "HDR (HLG)"
    return "SDR" if gamma else "Unknown"


def playback_lines(info: Mapping[str, Any], provider: str = "") -> list[tuple[str, str]]:
    """Rows for the on-screen playback info. Unknown values say "Unknown"."""
    def kbps(value: Any) -> str:
        number = _number(value)
        return f"{number / 1000:,.0f} kbps" if number else "Unknown"

    def text(value: Any, suffix: str = "") -> str:
        return f"{value}{suffix}" if value not in (None, "") else "Unknown"

    width, height = info.get("width"), info.get("height")
    fps, display = _number(info.get("fps")), _number(info.get("display_fps"))
    cache = _number(info.get("cache_seconds"))
    cache_bytes = _number(info.get("cache_bytes"))
    dropped = [value for value in (info.get("dropped"), info.get("decoder_dropped"))
               if isinstance(value, int)]
    position, duration = info.get("position"), info.get("duration")
    avsync = _number(info.get("avsync"))
    output_format = info.get("audio_output_format")
    renderer = ("SDR sRGB" if info.get("renderer_transfer") == "srgb"
                and info.get("renderer_primaries") == "bt.709" else "Unknown")
    return [
        ("Video", f"{width}×{height}" if width and height else "Unknown"),
        ("Video codec", text(info.get("video_format") or info.get("video_codec"))),
        ("Frame rate", f"{fps:.3f} fps" if fps else "Unknown"),
        ("Display refresh", f"{display:.3f} Hz" if display else "Unknown"),
        ("Video bitrate", kbps(info.get("video_bitrate"))),
        ("HDR (source)", hdr_format(info)),
        ("Renderer target", renderer),
        ("Hardware decoder", "Software" if info.get("hwdec") == "no" else text(info.get("hwdec"))),
        ("Dropped frames", str(sum(dropped)) if dropped else "Unknown"),
        ("Mistimed frames", text(info.get("mistimed"))),
        ("Audio/video offset", f"{avsync * 1000:+.0f} ms" if avsync is not None else "Unknown"),
        ("Audio codec", text(info.get("audio_codec"))),
        ("Decoded audio channels", text(info.get("audio_channels"))),
        ("Output audio channels", text(info.get("audio_output_channels"))),
        ("Audio bitrate", kbps(info.get("audio_bitrate"))),
        ("Audio output", text(info.get("audio_out"))),
        ("Audio output format", text(output_format)),
        ("Requested audio device", text(info.get("audio_device"))),
        ("Buffer", (f"{cache:.0f} s" if cache is not None else "Unknown")
         + (f" · {cache_bytes / 1024 ** 2:.0f} MB" if cache_bytes else "")),
        ("Speed", f"{_number(info.get('speed')) or 1:g}×"),
        ("Position", f"{format_time(position)} / {format_time(duration)}"),
        ("Stream from", provider or "Unknown"),
    ]


def os_name() -> str:
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.platform()


def display_server() -> str:
    if os.environ.get("WAYLAND_DISPLAY"):
        return "Wayland" + (f" ({os.environ.get('XDG_CURRENT_DESKTOP')})"
                            if os.environ.get("XDG_CURRENT_DESKTOP") else "")
    if os.environ.get("DISPLAY"):
        return "X11"
    return "Unknown"


def vaapi() -> str:
    """VA-API driver as reported by ``vainfo`` (if installed). Call off the main loop."""
    if not any(Path("/dev/dri").glob("renderD*")):
        return "No GPU render device"
    if not shutil.which("vainfo"):
        return "Render device present (install libva-utils for details)"
    try:
        output = subprocess.run(["vainfo"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return "vainfo failed"
    driver = re.search(r"Driver version:\s*(.+)", output)
    profiles = sorted({match.split()[0] for match in re.findall(
        r"VAProfile(\w+)\s*:\s*VAEntrypointVLD", output)})
    if not driver:
        return "VA-API not available"
    return f"{driver.group(1).strip()} — decodes {', '.join(profiles) or 'nothing'}"


def size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def human(count: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if count < 1024 or unit == "GB":
            return f"{count:.0f} {unit}" if unit == "B" else f"{count:.1f} {unit}"
        count /= 1024
    return f"{count:.1f} GB"


def report(facts: list[tuple[str, str]], log_file: Path, lines: int = 300) -> str:
    """The exported text: facts, then the end of the log. Always sanitized."""
    body = [f"{name}: {value}" for name, value in facts]
    try:
        tail = log_file.read_text(errors="replace").splitlines()[-lines:]
    except OSError:
        tail = ["(no log file)"]
    return sanitize("\n".join(["xCinemaLab diagnostics", "", *body, "", "Recent log:", *tail]))



def export(path: Path, facts: list[tuple[str, str]], log_file: Path) -> Path:
    """Write a private report without following a pre-existing destination symlink."""
    content = report(facts, log_file)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        staged = Path(file.name)
        try:
            file.write(content)
            file.close()
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    return path
