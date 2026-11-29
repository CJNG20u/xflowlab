"""Application entry point."""
from __future__ import annotations

import logging
import os
import sys
from logging.handlers import QueueHandler, QueueListener
from queue import SimpleQueue

os.environ.setdefault("GSK_RENDERER", "gl")
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402

from .app_info import log_path  # noqa: E402
from .window import CinemaWindow  # noqa: E402

APP_ID = "io.github.cjng20u.xcinemalab"


class CinemaApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_activate(self) -> None:
        window = self.get_active_window()
        if window is None:
            window = CinemaWindow(self)
        window.present()


def main() -> int:
    debug = "--debug" in sys.argv
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    messages = SimpleQueue()
    logger = logging.getLogger()
    queue_handler = QueueHandler(messages)
    logger.addHandler(queue_handler)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    file_handler = logging.FileHandler(path)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    listener = QueueListener(messages, file_handler)
    listener.start()
    try:
        return CinemaApplication().run([arg for arg in sys.argv if arg != "--debug"])
    finally:
        logger.removeHandler(queue_handler)
        listener.stop()
        file_handler.close()


if __name__ == "__main__":
    raise SystemExit(main())
