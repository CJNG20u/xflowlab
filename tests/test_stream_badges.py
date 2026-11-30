import pytest

from src.stream_badges import Badges, parse_badges, sort_key


@pytest.mark.parametrize("text,expected", [
    ("Torrentio\n4k DV | HDR\nMovie.2019.2160p.DV.HDR.HEVC.Atmos.7.1-GRP\n💾 18.4 GB",
     ["4K", "Dolby Vision", "Atmos", "7.1", "HEVC", "18.4 GB"]),
    ("[RD+] 1080p\nShow.S01E02.1080p.WEB-DL.DDP5.1.x264 💾 2.1 GB",
     ["1080p", "5.1", "H.264", "2.1 GB", "Cached"]),
    ("1080p HDR10 x265", ["1080p", "HDR10", "HEVC"]),
    ("720p HDR10+ AV1 700 MB", ["720p", "HDR10+", "AV1", "700 MB"]),
    ("Movie 480p ⚡", ["480p", "Cached"]),
    ("Some stream", []),
])
def test_labels(text, expected):
    assert parse_badges(text).labels() == expected


def test_size_from_behavior_hints_wins():
    badges = parse_badges("1080p 2 GB", 5 * 1024 ** 3)
    assert badges.size == "5.0 GB" and badges.size_bytes == 5 * 1024 ** 3


def test_words_not_matched_inside_others():
    # "ts" / "sd" / "dv" must not match inside ordinary words.
    assert parse_badges("Christmas Dvd Adventures").labels() == []


def test_sort_order():
    streams = [(1, 0, parse_badges("720p")), (0, 1, parse_badges("1080p")),
               (0, 0, parse_badges("4K")), (0, 2, Badges())]
    ordered = sorted(streams, key=lambda item: sort_key(*item))
    assert [badges.resolution for _, _, badges in ordered] == ["4K", "1080p", "", "720p"]


def test_release_group():
    assert parse_badges("Torrentio\nMovie.2019.2160p.DV.HEVC.Atmos.7.1-GRP\n18 GB").group == "GRP"
    assert parse_badges("Show.S01E02.1080p.WEB-DL.DDP5.1.H.264-NTb.mkv").group == "NTb"
    # No scene-style name, or a format word after the dash: unknown, not guessed.
    assert parse_badges("Show S01E02 1080p WEB-DL").group == ""
    assert parse_badges("Show.S01E02.1080p.WEB-DL").group == ""
