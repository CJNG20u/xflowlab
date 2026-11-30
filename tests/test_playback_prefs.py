from src.playback_logic import Scrubber
from src.playback_prefs import (
    PlaybackPrefs, Recovery, SeriesPrefs, delay_label, recall_series, remember_series,
    speed_label, still_watching_due,
)


def test_prefs_load_validate_and_cycle():
    assert PlaybackPrefs.load(None) == PlaybackPrefs()
    assert PlaybackPrefs.load({"seek_s": 7, "resume": "x", "keep_awake": 0}) == PlaybackPrefs()
    prefs = PlaybackPrefs.load({"seek_s": 30, "watched_percent": 85, "keep_awake": False})
    assert prefs.seek_s == 30 and prefs.watched_fraction == 0.85 and not prefs.keep_awake
    assert PlaybackPrefs.load(prefs.dump()) == prefs
    assert PlaybackPrefs().cycled("seek_s").seek_s == 15
    assert PlaybackPrefs(seek_s=30).cycled("seek_s").seek_s == 5
    assert PlaybackPrefs().cycled("resume").resume == "Start over"


def test_series_prefs_speed_and_delays():
    prefs = SeriesPrefs()
    assert speed_label(prefs.speed) == "Normal"
    assert prefs.next_speed().speed == 1.25
    assert SeriesPrefs(speed=2.0).next_speed().speed == 0.5
    shifted = prefs.shifted("audio_delay_ms", -3)
    assert shifted.audio_delay_ms == -300 and delay_label(shifted.audio_delay_ms) == "-300 ms"
    assert prefs.shifted("sub_delay_ms", 500).sub_delay_ms == 10_000  # clamped
    assert SeriesPrefs.load({"speed": True, "audio_delay_ms": 99999}) == \
        SeriesPrefs(audio_delay_ms=10_000)


def test_series_memory():
    stored = remember_series({}, "tt1", SeriesPrefs(speed=1.5))
    assert recall_series(stored, "tt1").speed == 1.5
    assert recall_series(stored, "tt2") == SeriesPrefs()
    assert remember_series(stored, "tt1", SeriesPrefs()) == {}  # defaults aren't stored
    for number in range(205):
        stored = remember_series(stored, f"tt{number}", SeriesPrefs(sub_delay_ms=100))
    assert len(stored) == 200


def test_recovery_limits_and_refills():
    recovery = Recovery(2, stable_s=60)
    assert not recovery.should_retry(False, 0)  # never started: a bad stream, not a drop
    assert recovery.should_retry(True, 10)
    assert recovery.should_retry(True, 20)
    assert not recovery.should_retry(True, 30)  # budget used: give up, no loop
    assert not recovery.should_retry(True, 100)  # elapsed wall time alone never refills it
    recovery.played(100, 20)
    for now in range(105, 161, 5):
        recovery.played(now, 20 + now - 100)
    assert recovery.should_retry(True, 161)  # actual continuous playback refilled it
    assert not Recovery(0).should_retry(True, 0)


def test_still_watching_and_seek_step():
    assert not still_watching_due(5, PlaybackPrefs(still_watching=0))
    assert still_watching_due(3, PlaybackPrefs(still_watching=3))
    assert not still_watching_due(2, PlaybackPrefs(still_watching=3))
    scrubber = Scrubber()
    assert scrubber.step(0, 1, base=30) == 30



def test_recovery_does_not_refill_while_stalled_and_distinguishes_premature_end():
    from src.playback_prefs import premature_end

    recovery = Recovery(1, stable_s=20)
    assert recovery.should_retry(True, 0)
    for now in range(5, 61, 5):
        recovery.played(now, 100)
    assert not recovery.should_retry(True, 61)
    assert premature_end(110, 180, network=True)
    assert not premature_end(178, 180, network=True)
    assert not premature_end(110, 0, network=True)
    assert not premature_end(110, 180, network=False)


def test_refresh_match_waits_until_player_reveals_frame_rate():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from src.views.playback import PlaybackView

    match = Mock()
    view = SimpleNamespace(started=True, match_refresh=match,
                           player=SimpleNamespace(video_fps=Mock(side_effect=[None, 23.976])))
    PlaybackView.check_refresh(view)
    match.assert_not_called()
    PlaybackView.check_refresh(view)
    match.assert_called_once_with(23.976)
    assert view.match_refresh is None
