from dataclasses import replace

from src.av_settings import (
    AVPrefs, cycle, hwdec_mode, mpv_options, passthrough_label,
)
from src.display import pick_rate


def test_defaults_are_light_and_change_nothing_risky():
    options = mpv_options(AVPrefs())
    assert options["hwdec"] == "auto-copy-safe" and options["scale"] == "bilinear"
    assert options["audio-spdif"] == "" and options["af"] == ""
    assert options["volume"] == "100" and options["video-zoom"] == "0.0000"
    assert options["audio-device"] == "auto"
    assert mpv_options(AVPrefs(), "off")["hwdec"] == "no"
    assert mpv_options(AVPrefs(), "vaapi")["hwdec"] == "vaapi-copy"
    assert hwdec_mode("weird") == "auto"


def test_load_validate_and_toggle():
    assert AVPrefs.load({"scaling": "Ultra", "boost": 999, "passthrough": "ac3"}) == AVPrefs()
    prefs = AVPrefs.load({"match_refresh": True, "passthrough": ["truehd", "ac3", "bogus"],
                          "channels": "5.1", "normalize": True, "boost": 150, "zoom": 10,
                          "audio_device": "pulse/hdmi", "audio_delay_ms": -100})
    assert prefs.passthrough == ("ac3", "truehd")  # known codes, canonical order
    assert AVPrefs.load(prefs.dump()) == prefs
    options = mpv_options(prefs)
    assert options["audio-spdif"] == "" and options["audio-channels"] == "5.1"
    surround = replace(prefs, normalize=False)
    assert mpv_options(surround)["audio-spdif"] == "ac3,truehd"
    stereo = replace(surround, channels="Stereo")
    assert mpv_options(stereo)["audio-spdif"] == "" and mpv_options(stereo)["audio-channels"] == "stereo"
    assert options["af"].startswith("lavfi=[dynaudnorm") and options["volume-max"] == "150"
    assert options["audio-device"] == "pulse/hdmi"
    assert abs(float(options["video-zoom"]) - 0.1375) < 0.001
    assert prefs.toggled_passthrough("ac3").passthrough == ("truehd",)
    assert passthrough_label(surround) == "Dolby Digital, Dolby TrueHD"
    assert passthrough_label(prefs).startswith("Off")
    assert passthrough_label(AVPrefs()).startswith("Off")
    assert cycle(("a", "b"), "b") == "a" and cycle(("a", "b"), "x") == "a"


def test_refresh_rate_matching():
    assert pick_rate(23.976, [60.0, 59.94, 24.0, 23.976]) == 23.976
    assert pick_rate(25, [60.0, 50.0]) == 50.0
    assert pick_rate(29.97, [24.0]) is None  # unsupported: keep the current mode
