"""Application entry point."""
from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("GSK_RENDERER", "gl")
import gi  # noqa: E402

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio  # noqa: E402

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
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "xcinemalab"
    state.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=state / "xcinemalab.log",
                        level=logging.DEBUG if debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return CinemaApplication().run([arg for arg in sys.argv if arg != "--debug"])


if __name__ == "__main__":
    raise SystemExit(main())
