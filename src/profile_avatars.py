"""Local profile illustration assets and bounded custom photo imports."""
from __future__ import annotations

import base64
import os
import stat
from functools import lru_cache
from pathlib import Path

import gi

from .images import ImageLoader

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gdk, GdkPixbuf, GLib  # noqa: E402


BUILTINS = {"fox": "Fox", "robot": "Robot", "explorer": "Explorer", "astronaut": "Astronaut"}
ASSETS = Path(__file__).with_name("avatar_art")
CUSTOM_PREFIX = "photo:"
MAX_INPUT = 8 * 1024 * 1024
MAX_STORED = 96 * 1024
PHOTO_SIZE = 128
SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


def read_builtins() -> dict[str, bytes]:
    result = {}
    for key in BUILTINS:
        try:
            result[key] = (ASSETS / f"{key}.jpg").read_bytes()
        except OSError:
            continue
    return result


def recent_pictures(directories: tuple[Path, ...]) -> list[Path]:
    options = []
    for directory in directories:
        try:
            with os.scandir(directory) as candidates:
                for index, entry in enumerate(candidates):
                    if index >= 700:
                        break
                    path = Path(entry.path)
                    if path.suffix.lower() in SUFFIXES and entry.is_file(follow_symlinks=False):
                        info = entry.stat(follow_symlinks=False)
                        if 0 < info.st_size <= MAX_INPUT:
                            options.append((info.st_mtime_ns, path))
        except OSError:
            continue
    return [path for _, path in sorted(set(options), reverse=True)[:16]]


def import_picture(path: Path) -> str:
    try:
        # O_NONBLOCK lets the regular-file check reject named pipes without waiting.
        descriptor = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError("Choose a regular image file.")
            data = source.read(MAX_INPUT + 1)
    except OSError:
        raise ValueError("Could not open that picture.") from None
    if len(data) > MAX_INPUT:
        raise ValueError("Choose a picture smaller than 8 MB.")
    jpeg_or_png = data.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
    webp = data.startswith(b"RIFF") and data[8:12] == b"WEBP"
    if not (jpeg_or_png or webp):
        raise ValueError("Choose a JPEG, PNG or WebP picture.")
    try:
        pixbuf = ImageLoader._decode(data, PHOTO_SIZE * 3, PHOTO_SIZE * 3)
        oriented = pixbuf.apply_embedded_orientation() or pixbuf
        width, height = oriented.get_width(), oriented.get_height()
        edge = min(width, height)
        if edge < 16:
            raise ValueError("Choose a picture at least 16 pixels wide and high.")
        square = oriented.new_subpixbuf((width - edge) // 2, (height - edge) // 2, edge, edge)
        resized = square.scale_simple(PHOTO_SIZE, PHOTO_SIZE, GdkPixbuf.InterpType.BILINEAR)
        pixel_format = (Gdk.MemoryFormat.R8G8B8A8 if resized.get_has_alpha()
                        else Gdk.MemoryFormat.R8G8B8)
        pixels = GLib.Bytes.new(resized.get_pixels())
        image = Gdk.MemoryTexture.new(PHOTO_SIZE, PHOTO_SIZE, pixel_format, pixels,
                                      resized.get_rowstride())
        encoded = image.save_to_png_bytes().get_data()
    except GLib.Error:
        raise ValueError("That picture could not be decoded.") from None
    stored = CUSTOM_PREFIX + base64.b64encode(encoded).decode("ascii")
    if len(stored) > MAX_STORED:
        raise ValueError("Could not save that picture.")
    return stored


@lru_cache(maxsize=24)
def texture(data: bytes) -> Gdk.Texture | None:
    """Decode small, already-resized images once per process."""
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
    except GLib.Error:
        return None


def avatar_texture(value: str, builtins: dict[str, bytes]) -> Gdk.Texture | None:
    data = builtins.get(value)
    if data is None and value.startswith(CUSTOM_PREFIX) and len(value) <= MAX_STORED:
        try:
            data = base64.b64decode(value.removeprefix(CUSTOM_PREFIX), validate=True)
        except ValueError:
            return None
    return texture(data) if data else None
