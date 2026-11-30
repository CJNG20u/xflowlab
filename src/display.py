"""Auto frame rate (AFR): switch the TV's refresh rate to match the video.

Wayland apps can't change the display mode themselves, so this uses the
desktop's own tool — ``kscreen-doctor`` on KDE Plasma (incl. Plasma Bigscreen),
``xrandr`` on X11. The resolution is kept; only the refresh rate changes, and
the original mode is restored when playback stops or xCinemaLab exits.
"""

from __future__ import annotations

from typing import Any

import json
import logging
import os
import re
import shutil
import subprocess

log = logging.getLogger(__name__)


def target_rates(fps: float) -> list[float]:
    """Refresh rates that show ``fps`` without judder, best first."""
    if not fps or fps <= 0:
        return []
    out = []
    for mult in (1, 2, 3, 4, 5):
        hz = fps * mult
        if 23 <= hz <= 121:
            out.append(hz)
    return out


def pick_rate(fps: float, available: list[float], tol: float = 0.06) -> float | None:
    """The available refresh rate that best matches ``fps`` (``None`` if none fits)."""
    for hz in target_rates(fps):
        close = [r for r in available if abs(r - hz) <= tol]
        if close:
            return min(close, key=lambda r: abs(r - hz))
    return None


def rate_label(rate: float) -> str:
    return f"{rate:.3f}".rstrip("0").rstrip(".") + " Hz"


class _KScreen:
    tool = "kscreen-doctor"

    def __init__(self) -> None:
        self.original: tuple[str, str] | None = None  # output name, mode id

    def _outputs(self) -> list[dict[str, Any]]:
        out = subprocess.run([self.tool, "-j"], capture_output=True, text=True,
                             timeout=10, check=True).stdout
        data = json.loads(out[out.index("{"):]) if "{" in out else {}
        return [item for item in data.get("outputs", []) if isinstance(item, dict)
                and item.get("enabled") and item.get("connected", True)]

    def _output(self, connector: str) -> dict[str, Any]:
        outputs = self._outputs()
        if connector:
            return next((item for item in outputs if item.get("name") == connector), {})
        return outputs[0] if len(outputs) == 1 else {}

    def _set(self, output: str, mode: str) -> None:
        subprocess.run([self.tool, f"output.{output}.mode.{mode}"], capture_output=True,
                       timeout=15, check=True)

    def switch(self, fps: float, connector: str = "") -> str | None:
        output = self._output(connector)
        modes = output.get("modes", [])
        current = next((mode for mode in modes if str(mode.get("id")) ==
                        str(output.get("currentModeId"))), None)
        if current is None:
            return None
        same_size = [mode for mode in modes if mode.get("size") == current.get("size")]
        rates = [float(mode.get("refreshRate") or 0) for mode in same_size]
        rate = pick_rate(fps, rates)
        if rate is None:
            return None
        mode = str(same_size[rates.index(rate)]["id"])
        if mode == str(current["id"]):
            return rate_label(rate)
        connector = str(output["name"])
        if self.original is not None and self.original[0] != connector:
            return None
        if self.original is None:
            self.original = connector, str(current["id"])
        self._set(connector, mode)
        return rate_label(rate) if str(self._output(connector).get("currentModeId")) == mode else None

    def restore(self) -> None:
        if self.original:
            connector, mode = self.original
            self._set(connector, mode)
            if str(self._output(connector).get("currentModeId")) != mode:
                raise ValueError("KScreen did not restore the original mode")
            self.original = None


class _XRandr:
    tool = "xrandr"
    _MODE = re.compile(r"^\s+(\d+x\d+\S*)\s+(.*)$")

    def __init__(self) -> None:
        self.original: tuple[str, str, str] | None = None  # output, mode name, rate

    def _state(self, connector: str) -> tuple[str, str, str, list[float]] | None:
        out = subprocess.run([self.tool, "--current"], capture_output=True, text=True,
                             timeout=10, check=True).stdout
        connected = [line for line in out.splitlines() if " connected" in line]
        if connector:
            heading = next((line for line in connected if line.split()[0] == connector), "")
        else:
            heading = connected[0] if len(connected) == 1 else ""
        if not heading:
            return None
        name = heading.split()[0]
        current_mode, current_rate, rates = "", "", {}
        for line in out.split(heading, 1)[1].lstrip("\n").splitlines():
            if not line.startswith(" "):
                break
            match = self._MODE.match(line)
            if match is None:
                continue
            mode, values = match.groups()
            for token in values.split():
                rate = re.match(r"([0-9]+(?:\.[0-9]+)?)", token)
                if rate:
                    rates.setdefault(mode, []).append(float(rate[0]))
                    if "*" in token:
                        current_mode, current_rate = mode, rate[0]
        if not current_rate:
            return None
        return name, current_mode, current_rate, rates.get(current_mode, [])

    def _set(self, output: str, mode: str, rate: str) -> None:
        subprocess.run([self.tool, "--output", output, "--mode", mode, "--rate", rate],
                       capture_output=True, timeout=15, check=True)

    def switch(self, fps: float, connector: str = "") -> str | None:
        state = self._state(connector)
        if state is None:
            return None
        name, mode, current, rates = state
        rate = pick_rate(fps, rates)
        if rate is None:
            return None
        if float(current) == rate:
            return rate_label(rate)
        if self.original is not None and self.original[0] != name:
            return None
        if self.original is None:
            self.original = name, mode, current
        self._set(name, mode, f"{rate:.3f}")
        verified = self._state(name)
        return (rate_label(rate) if verified and verified[1] == mode
                and abs(float(verified[2]) - rate) < .02 else None)

    def restore(self) -> None:
        if self.original:
            name, mode, rate = self.original
            self._set(name, mode, rate)
            verified = self._state(name)
            if verified is None or verified[1] != mode or abs(float(verified[2]) - float(rate)) >= .02:
                raise ValueError("xrandr did not restore the original mode")
            self.original = None


class FrameRateMatcher:
    def __init__(self) -> None:
        self.backend: _KScreen | _XRandr | None = None
        if shutil.which("kscreen-doctor") and os.environ.get("WAYLAND_DISPLAY"):
            self.backend = _KScreen()
        elif shutil.which("xrandr") and os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            self.backend = _XRandr()
        elif shutil.which("kscreen-doctor"):
            self.backend = _KScreen()

    def available(self) -> bool:
        return self.backend is not None

    def match(self, fps: float | None, connector: str = "") -> str | None:
        """Switch to a rate for ``fps``; returns a label like ``"50 Hz"`` or ``None``."""
        if not fps or self.backend is None:
            return None
        try:
            return self.backend.switch(float(fps), connector)
        except (OSError, ValueError, subprocess.SubprocessError, KeyError) as e:
            log.warning("AFR: could not switch refresh rate: %s", e)
            return None

    def describe(self) -> str:
        """Refresh rates offered at the current resolution, and any HDR state the desktop
        reports (KDE only). For diagnostics; never used to claim HDR output."""
        if not isinstance(self.backend, _KScreen):
            return "Refresh switching via xrandr" if self.backend else "Not available"
        try:
            outputs = self.backend._outputs()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return f"kscreen-doctor failed: {e}"
        if not outputs:
            return "No output reported"
        o = next((o for o in outputs if o.get("priority") == 1), outputs[0])
        modes = o.get("modes", [])
        cur = next((m for m in modes if str(m.get("id")) == str(o.get("currentModeId"))), {})
        rates = sorted({round(float(m.get("refreshRate", 0)), 3) for m in modes
                        if m.get("size") == cur.get("size")})
        hdr = {k: v for k, v in o.items() if "hdr" in k.lower() and not isinstance(v, (dict, list))}
        text = f"{o.get('name', '?')}: {', '.join(f'{r:g}' for r in rates) or '?'} Hz"
        if hdr:
            text += " · " + ", ".join(f"{k}={v}" for k, v in sorted(hdr.items()))
        return text

    def restore(self) -> None:
        if self.backend is None:
            return
        try:
            self.backend.restore()
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            log.warning("AFR: could not restore refresh rate: %s", e)
