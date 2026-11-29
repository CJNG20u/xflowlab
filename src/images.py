"""Load artwork off the main loop and keep a bounded, reusable disk cache."""
from __future__ import annotations

import hashlib
import os
import tempfile
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit

import gi
import requests

gi.require_version("Gdk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

MAX_DOWNLOAD = 8 * 1024 * 1024
MAX_CACHE = 128 * 1024 * 1024


def average_rgb(pixels: bytes, width: int, height: int, rowstride: int,
                channels: int) -> tuple[float, float, float] | None:
    """Mean RGB over all pixels of a packed 8-bit buffer (alpha ignored)."""
    if width <= 0 or height <= 0 or channels < 3:
        return None
    totals = [0, 0, 0]
    for y in range(height):
        row = y * rowstride
        for x in range(width):
            offset = row + x * channels
            totals[0] += pixels[offset]
            totals[1] += pixels[offset + 1]
            totals[2] += pixels[offset + 2]
    count = width * height
    return (totals[0] / count, totals[1] / count, totals[2] / count)


class ImageLoader:
    def __init__(self, directory: Path | None = None) -> None:
        root = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
        self.directory = directory if directory is not None else root / "xcinemalab/images"
        self.session = requests.Session()
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="artwork")
        self.lock = Lock()
        self.pending: dict[tuple[str, int, int, int], Future] = {}
        self.closed = False
        self.cache_generation = 0
        self.colors: dict[str, tuple[float, float, float] | None] = {}

    def show(self, picture: Gtk.Picture, url: object, width: int, height: int, *,
             current: Callable[[], bool] | None = None,
             ready: Callable[[], None] | None = None) -> None:
        """Load ``url`` into ``picture`` off the main loop.

        ``current`` is asked again when the image arrives; if it says False (the user has
        moved on during fast remote navigation) the stale image is dropped. ``ready`` runs
        after the image was applied.
        """
        if self.closed or not isinstance(url, str):
            return
        try:
            if urlsplit(url).scheme not in ("http", "https"):
                return
        except ValueError:
            return
        key = (url, width, height, self.cache_generation)
        future = self.pending.get(key)
        if future is None:
            future = self.pool.submit(self._load, *key)
            self.pending[key] = future
            future.add_done_callback(lambda _: GLib.idle_add(self._forget, key))

        def apply(result: Future) -> bool:
            if not self.closed and (current is None or current()):
                try:
                    pixbuf = result.result()
                except (OSError, ValueError, GLib.Error, requests.RequestException):
                    pass
                else:
                    picture.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
                    if ready is not None:
                        ready()
            return GLib.SOURCE_REMOVE

        future.add_done_callback(lambda result: GLib.idle_add(apply, result))

    def average_color(self, url: object,
                      done: Callable[[tuple[float, float, float] | None], None]) -> None:
        """Average RGB of an artwork, computed off the main loop and cached per URL."""
        if self.closed or not isinstance(url, str) or not url:
            done(None)
            return
        if url in self.colors:
            done(self.colors[url])
            return

        def compute() -> tuple[float, float, float] | None:
            pixbuf = self._load(url, 24, 24, self.cache_generation)
            return average_rgb(pixbuf.get_pixels(), pixbuf.get_width(), pixbuf.get_height(),
                               pixbuf.get_rowstride(), pixbuf.get_n_channels())

        def apply(future: Future) -> bool:
            if self.closed:
                return GLib.SOURCE_REMOVE
            try:
                color = future.result()
            except (OSError, ValueError, GLib.Error, requests.RequestException):
                color = None
            self.colors[url] = color
            if len(self.colors) > 512:
                self.colors.pop(next(iter(self.colors)))
            done(color)
            return GLib.SOURCE_REMOVE

        self.pool.submit(compute).add_done_callback(lambda future: GLib.idle_add(apply, future))

    def _forget(self, key: tuple[str, int, int, int]) -> bool:
        self.pending.pop(key, None)
        return GLib.SOURCE_REMOVE

    @staticmethod
    def _decode(data: bytes, width: int, height: int) -> GdkPixbuf.Pixbuf:
        loader = GdkPixbuf.PixbufLoader.new()

        def scale(_loader: GdkPixbuf.PixbufLoader, w: int, h: int) -> None:
            factor = min(width / w, height / h, 1)
            loader.set_size(max(1, int(w * factor)), max(1, int(h * factor)))

        loader.connect("size-prepared", scale)
        try:
            loader.write(data)
        finally:
            loader.close()
        pixbuf = loader.get_pixbuf()
        if pixbuf is None:
            raise ValueError("No artwork decoded")
        return pixbuf

    def _load(self, url: str, width: int, height: int,
              generation: int) -> GdkPixbuf.Pixbuf:
        path = self.directory / (hashlib.sha256(url.encode()).hexdigest() + ".img")
        try:
            with self.lock, path.open("rb") as cached:
                data = cached.read(MAX_DOWNLOAD + 1)
            if len(data) > MAX_DOWNLOAD:
                raise ValueError("Artwork exceeds size limit")
            pixbuf = self._decode(data, width, height)
        except (OSError, ValueError, GLib.Error):
            pass
        else:
            try:
                os.utime(path)
            except OSError:
                pass
            return pixbuf

        data = bytearray()
        with self.session.get(url, timeout=10, stream=True) as response:
            response.raise_for_status()
            for chunk in response.iter_content(65536):
                data.extend(chunk)
                if len(data) > MAX_DOWNLOAD:
                    raise ValueError("Artwork exceeds size limit")
        pixbuf = self._decode(bytes(data), width, height)
        try:
            with self.lock:
                if generation == self.cache_generation:
                    self._save(path, data)
        except OSError:
            pass
        return pixbuf

    def _save(self, path: Path, data: bytearray) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as output:
            temp = Path(output.name)
            try:
                output.write(data)
                output.close()
                temp.replace(path)
            finally:
                temp.unlink(missing_ok=True)
        files = [(entry.stat(), entry) for entry in self.directory.glob("*.img")]
        total = sum(stat.st_size for stat, _ in files)
        for stat, entry in sorted(files, key=lambda pair: pair[0].st_mtime_ns):
            if total <= MAX_CACHE:
                break
            entry.unlink()
            total -= stat.st_size

    def clear(self) -> int:
        """Remove cached files and prevent in-flight downloads from restoring them."""
        with self.lock:
            self.cache_generation += 1
            count = 0
            for entry in self.directory.glob("*.img"):
                entry.unlink()
                count += 1
            return count

    def close(self) -> None:
        self.closed = True
        self.pool.shutdown(wait=False, cancel_futures=True)

    def finish_close(self) -> None:
        self.pool.shutdown(wait=True, cancel_futures=True)
        self.session.close()
