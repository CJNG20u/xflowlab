import pytest

from src.subtitles import COLORS, SubtitleStyle, color_name


def test_defaults_and_round_trip():
    style = SubtitleStyle()
    assert SubtitleStyle.load(style.dump()) == style
    assert SubtitleStyle.load("junk") == style
    assert SubtitleStyle.load({"position": 7, "color": "red", "back_opacity": True}) == style


def test_cycling():
    style = SubtitleStyle()
    assert style.cycled("bold").bold is True
    assert style.cycled("position").position == 5
    assert SubtitleStyle(position=50).cycled("position").position == 0
    assert style.cycled("color").color == COLORS["Yellow"]
    assert style.cycled("back_opacity").back_opacity == 25
    assert style.cycled("styled_ass").styled_ass is False
    with pytest.raises(KeyError):
        style.cycled("nope")


def test_mpv_options():
    options = SubtitleStyle(position=20, bold=True, back_opacity=50, styled_ass=False).mpv_options()
    assert options["sub-pos"] == "80"
    assert options["sub-bold"] == "yes"
    assert options["sub-back-color"] == "#80000000"
    assert options["sub-border-style"] == "background-box"
    assert options["sub-ass-override"] == "force"
    assert SubtitleStyle().mpv_options()["sub-border-style"] == "outline-and-shadow"


def test_preview_css():
    css = SubtitleStyle(color=COLORS["Yellow"], back_opacity=75).preview_css(1.5)
    assert "color: #FFE14D" in css and "font-size: 45px" in css
    assert "rgba(0, 0, 0, 0.75)" in css and "text-shadow: none" in css
    assert color_name("#FFE14D") == "Yellow" and color_name("#123456") == "#123456"
