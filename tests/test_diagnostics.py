from src.diagnostics import hdr_format, human, playback_lines, report, sanitize


def test_sanitize_removes_links_and_secrets():
    text = ('GET https://torrentio.test/realdebrid=ABCDEF1234567890abcdef1234567890XY/stream '
            'failed; access_token=abc123 "api_key": "zzz" stremio://addon.test/x/manifest.json')
    clean = sanitize(text)
    assert "realdebrid" not in clean and "ABCDEF" not in clean
    assert "<torrentio.test>" in clean and "<addon.test>" in clean
    assert "access_token=<hidden>" in clean and "abc123" not in clean
    assert "zzz" not in clean
    assert sanitize("a" * 40) == "<hidden>"


def test_playback_lines_report_only_known_values():
    rows = dict(playback_lines({"width": 3840, "height": 2160, "fps": 23.976,
                                "video_format": "hevc", "gamma": "pq", "hwdec": "vaapi-copy",
                                "dropped": 2, "decoder_dropped": 1, "video_bitrate": 25_000_000,
                                "cache_seconds": 41.2, "speed": 1.0, "position": 61,
                                "duration": 7200}, "Torrentio"))
    assert rows["Video"] == "3840×2160" and rows["Frame rate"] == "23.976 fps"
    assert rows["HDR (source)"].startswith("HDR (PQ") and rows["Dropped frames"] == "3"
    assert rows["Video bitrate"] == "25,000 kbps" and rows["Stream from"] == "Torrentio"
    assert rows["Position"] == "1:01 / 2:00:00"
    empty = dict(playback_lines({}))
    assert empty["Video"] == "Unknown" and empty["HDR (source)"] == "Unknown"
    assert empty["Hardware decoder"] == "Software" and empty["Audio output"] == "Unknown"
    assert hdr_format({"gamma": "bt.1886"}) == "SDR"


def test_report_and_sizes(tmp_path):
    log = tmp_path / "x.log"
    log.write_text("line https://secret.test/key=1/manifest.json\n")
    text = report([("App", "1.0")], log)
    assert "App: 1.0" in text and "<secret.test>" in text and "key=1" not in text
    assert "(no log file)" in report([], tmp_path / "missing.log")
    assert human(512) == "512 B" and human(3 * 1024 ** 2) == "3.0 MB"
