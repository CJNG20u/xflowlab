"""Application metadata shared by Settings and logging."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

try:
    from .build_config import BUILD_COMMIT, VERSION
except ImportError:
    VERSION = "1.51.0"
    BUILD_COMMIT = ""


def log_path() -> Path:
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
    return state / "xcinemalab/xcinemalab.log"


def build_commit() -> str:
    if BUILD_COMMIT:
        return BUILD_COMMIT
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parent.parent,
            check=True, capture_output=True, text=True, timeout=2,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "Unavailable"
