"""Home-theater audio/video settings and the mpv options they become (pure logic).

Stored per profile as ``av``. Hardware decoding keeps its older key ``hwdec`` ("auto"/"off",
now also "vaapi") so existing profiles don't change.

Nothing here claims a capability: passthrough only asks mpv to send the bitstream to the
receiver for the formats you tick; whether the receiver decodes them is up to it. HDR content is
tone-mapped to the SDR picture GTK shows (mpv's ``tone-mapping``); there is no HDR output path.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace

SETTING = "av"
HWDEC_SETTING = "hwdec"
HWDEC = {"auto": ("Auto", "auto-copy-safe"), "vaapi": ("VA-API", "vaapi-copy"),
         "off": ("Off (software)", "no")}
SCALING = {"Fast": ("bilinear", "bilinear"), "Balanced": ("spline36", "spline36"),
           "Sharp": ("ewa_lanczossharp", "spline36")}
DEINTERLACE = {"Auto": "auto", "On": "yes", "Off": "no"}
TONE_MAPPING = {"Auto": "auto", "BT.2390": "bt.2390", "Hable": "hable", "Mobius": "mobius",
                "Clip": "clip"}
ZOOMS = (0, 5, 10, 15)  # percent
CHANNELS = {"Auto": "auto-safe", "Stereo": "stereo", "5.1": "5.1", "7.1": "7.1"}
BOOSTS = (100, 120, 150)
AUDIO_DELAYS = (-300, -200, -100, -50, 0, 50, 100, 200, 300)
# mpv audio-spdif codec names → what people call them.
PASSTHROUGH = {"ac3": "Dolby Digital", "eac3": "Dolby Digital Plus", "truehd": "Dolby TrueHD",
               "dts": "DTS", "dts-hd": "DTS-HD"}


def _choice(value: object, options: object, default: object) -> object:
    if isinstance(value, bool):
        return default
    try:
        return value if value in options else default  # type: ignore[operator]
    except TypeError:
        return default


def cycle(options: tuple | list, current: object) -> object:
    index = options.index(current) if current in options else -1
    return options[(index + 1) % len(options)]


@dataclass(frozen=True)
class AVPrefs:
    match_refresh: bool = False
    scaling: str = "Fast"  # bilinear: lightest for an i3 iGPU
    deinterlace: str = "Auto"
    tone_mapping: str = "Auto"
    zoom: int = 0
    passthrough: tuple[str, ...] = ()
    audio_device: str = ""  # "" = system default
    channels: str = "Auto"
    normalize: bool = False
    boost: int = 100
    audio_delay_ms: int = 0  # added to the per-series offset

    @classmethod
    def load(cls, stored: object) -> AVPrefs:
        data = stored if isinstance(stored, dict) else {}
        passthrough = data.get("passthrough")
        device = data.get("audio_device")
        return cls(
            data.get("match_refresh") is True,
            str(_choice(data.get("scaling"), SCALING, "Fast")),
            str(_choice(data.get("deinterlace"), DEINTERLACE, "Auto")),
            str(_choice(data.get("tone_mapping"), TONE_MAPPING, "Auto")),
            int(_choice(data.get("zoom"), ZOOMS, 0)),
            tuple(code for code in PASSTHROUGH if isinstance(passthrough, list)
                  and code in passthrough),
            device if isinstance(device, str) else "",
            str(_choice(data.get("channels"), CHANNELS, "Auto")),
            data.get("normalize") is True,
            int(_choice(data.get("boost"), BOOSTS, 100)),
            int(_choice(data.get("audio_delay_ms"), AUDIO_DELAYS, 0)),
        )

    def dump(self) -> dict[str, object]:
        data = asdict(self)
        data["passthrough"] = list(self.passthrough)
        return data

    def toggled_passthrough(self, code: str) -> AVPrefs:
        codes = set(self.passthrough) ^ {code}
        return replace(self, passthrough=tuple(item for item in PASSTHROUGH if item in codes))


def hwdec_mode(stored: object) -> str:
    """The stored ``hwdec`` key → "auto" | "vaapi" | "off"."""
    return stored if isinstance(stored, str) and stored in HWDEC else "auto"


def mpv_options(prefs: AVPrefs, hwdec: str = "auto") -> dict[str, str]:
    """mpv option name → value. Applied before each file; unknown names are skipped by mpv."""
    scale, cscale = SCALING[prefs.scaling]
    options = {
        "hwdec": HWDEC[hwdec_mode(hwdec)][1],
        "hwdec-software-fallback": "3",
        "scale": scale,
        "cscale": cscale,
        "dscale": "bilinear" if prefs.scaling == "Fast" else "mitchell",
        "deinterlace": DEINTERLACE[prefs.deinterlace],
        "tone-mapping": TONE_MAPPING[prefs.tone_mapping],
        "target-trc": "srgb",
        "target-prim": "bt.709",
        "target-colorspace-hint": "no",
        "video-zoom": f"{math.log2(1 + prefs.zoom / 100):.4f}",
        "audio-channels": CHANNELS[prefs.channels],
        "audio-spdif": "" if prefs.channels == "Stereo" or prefs.normalize
        else ",".join(prefs.passthrough),
        "audio-device": prefs.audio_device or "auto",
        "volume-max": str(max(130, prefs.boost)),
        "volume": str(prefs.boost),
        "af": "lavfi=[dynaudnorm=f=250:g=15]" if prefs.normalize else "",
    }
    return options


def passthrough_label(prefs: AVPrefs) -> str:
    if not prefs.passthrough:
        return "Off (decoded here)"
    if prefs.channels == "Stereo" or prefs.normalize:
        return "Off while stereo or normalization is active"
    return ", ".join(PASSTHROUGH[code] for code in prefs.passthrough)
