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
from .diagnostics import open_log, sanitize  # noqa: E402
from .rebrand import migrate as migrate_rebrand  # noqa: E402
from .window import CinemaWindow  # noqa: E402

APP_ID = "io.github.cjng20u.xflowlab"


class SanitizingFilter(logging.Filter):
    """Addon links can carry API keys or debrid tokens: the log only ever sees their host."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            message = "Unformattable log record suppressed."
        record.msg, record.args = sanitize(message), None
        return True


def log_crash(kind: str, error: BaseException | None) -> None:
    if error is not None:
        logging.getLogger("crash").error("Unhandled %s", kind,
                                         exc_info=(type(error), error, error.__traceback__))


class CinemaApplication(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def present_window(self) -> CinemaWindow:
        window = next((w for w in self.get_windows() if isinstance(w, CinemaWindow)), None)
        if window is None:
            window = CinemaWindow(self)
        # Present inside Gio's activation/open emission so GDK can use the
        # launcher's startup notification / Wayland activation token.
        window.present()
        return window

    def do_activate(self) -> None:
        self.present_window()

    def do_open(self, files: list[Gio.File], n_files: int, hint: str) -> None:
        window = self.present_window()
        window.open_title_uris(file.get_uri() for file in files)


def main() -> int:
    debug = "--debug" in sys.argv
    moved = migrate_rebrand()     # xCinemaLab -> xFlowLab folders, before anything opens them
    path = log_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    messages = SimpleQueue()
    logger = logging.getLogger()
    queue_handler = QueueHandler(messages)
    logger.addHandler(queue_handler)
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logging.getLogger("urllib3").setLevel(logging.INFO)
    try:
        private_log = open_log(path)
    except OSError:
        private_log = None
    file_handler = logging.StreamHandler(private_log)
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    file_handler.addFilter(SanitizingFilter())
    # Anything that escapes a callback is logged (sanitized) instead of vanishing.
    sys.excepthook = lambda kind, error, trace: log_crash("error in the main loop", error)
    import threading

    threading.excepthook = lambda args: log_crash(f"error in thread {args.thread}", args.exc_value)
    listener = QueueListener(messages, file_handler)
    listener.start()
    for folder in moved:
        logging.getLogger(__name__).info("Moved xCinemaLab data to %s", folder)
    try:
        return CinemaApplication().run([arg for arg in sys.argv if arg != "--debug"])
    finally:
        logger.removeHandler(queue_handler)
        listener.stop()
        file_handler.close()
        if private_log is not None:
            private_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
