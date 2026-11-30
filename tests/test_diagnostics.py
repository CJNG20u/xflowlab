from src.diagnostics import export, hdr_format, human, playback_lines, report, sanitize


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
    assert rows["HDR (source)"].startswith("HDR (PQ")
    assert rows["Video output dropped frames"] == "2"
    assert rows["Decoder dropped frames"] == "1"
    assert rows["Video bitrate"] == "25,000 kbps" and rows["Stream from"] == "Torrentio"
    assert rows["Position"] == "1:01 / 2:00:00"
    empty = dict(playback_lines({}))
    assert empty["Video"] == "Unknown" and empty["HDR (source)"] == "Unknown"
    assert empty["Hardware decoder"] == "Unknown" and empty["Audio output"] == "Unknown"
    observed = dict(playback_lines({"hwdec": "no", "audio_out": "pipewire",
                                   "audio_device": "auto", "audio_output_format": "spdif-ac3",
                                   "audio_output_channels": "stereo", "audio_channels": 6,
                                   "renderer_transfer": "srgb", "renderer_primaries": "bt.709"}))
    assert observed["Hardware decoder"] == "Software"
    assert observed["Audio output"] == "pipewire"
    assert observed["Requested audio device"] == "auto"
    assert observed["Audio output format"] == "spdif-ac3"
    assert observed["Output audio channels"] == "stereo"
    assert observed["Renderer target"] == "SDR sRGB"
    assert hdr_format({"gamma": "bt.1886"}) == "SDR"


def test_report_and_sizes(tmp_path):
    log = tmp_path / "x.log"
    log.write_text("line https://secret.test/key=1/manifest.json\n")
    text = report([("App", "1.0")], log)
    assert "App: 1.0" in text and "<secret.test>" in text and "key=1" not in text
    assert "(no log file)" in report([], tmp_path / "missing.log")
    assert human(512) == "512 B" and human(3 * 1024 ** 2) == "3.0 MB"



def test_diagnostics_export_is_private_and_masks_auth_header(tmp_path):
    log = tmp_path / "app.log"
    log.write_text("Authorization: Bearer example123\nx-emby-token: other123")
    existing = tmp_path / "existing"
    existing.write_text("original")
    output = tmp_path / "report.txt"
    output.symlink_to(existing)
    assert export(output, [], log) == output
    assert not output.is_symlink() and existing.read_text() == "original"
    assert output.stat().st_mode & 0o777 == 0o600
    assert "example123" not in output.read_text() and "other123" not in output.read_text()



def test_private_log_open_and_export_censor_quoted_keys(tmp_path):
    from src.diagnostics import open_log

    path = tmp_path / "app.log"
    with open_log(path) as log:
        log.write("{'password': 'two words', 'trakt-api-key': 'example', "
                  '"client-key": "personal"}')
    assert path.stat().st_mode & 0o777 == 0o600
    text = report([], path)
    assert all(value not in text for value in ("two words", "example", "personal"))
    alias = tmp_path / "alias.log"
    alias.symlink_to(path)
    import pytest
    with pytest.raises(OSError):
        open_log(alias)
    assert "(no log file)" in report([], alias)
