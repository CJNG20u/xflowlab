from src.ambient_prefs import AmbientPrefs, clock_position, due


def test_prefs_and_due():
    assert AmbientPrefs.load({"mode": "Disco", "timeout_min": True}) == AmbientPrefs()
    prefs = AmbientPrefs.load({"mode": "Artwork", "timeout_min": 5, "clock": False})
    assert AmbientPrefs.load(prefs.dump()) == prefs
    assert not due(AmbientPrefs(), 10_000, False)  # off by default
    assert due(prefs, 300, False) and not due(prefs, 299, False)
    assert not due(prefs, 10_000, True)  # never during playback


def test_clock_walks_within_the_screen():
    spots = {clock_position(minute, 1920, 1080, (400, 160)) for minute in range(12)}
    assert len(spots) == 12
    assert all(0 <= x <= 1520 and 0 <= y <= 920 for x, y in spots)
