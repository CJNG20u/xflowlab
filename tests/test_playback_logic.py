from src.playback_logic import Scrubber, format_time, skip_target

CHAPTERS = [(0.0, "Recap"), (60.0, "Opening"), (150.0, "Episode"), (2500.0, "Credits"),
            (2600.0, "Post-credits")]


def test_format_time():
    assert format_time(5) == "0:05"
    assert format_time(3725.9) == "1:02:05"
    assert format_time(None) == "--:--"
    assert format_time(float("nan")) == "--:--"


def test_skip_targets():
    assert skip_target(CHAPTERS, 10, 2700) == ("Skip intro", 60.0)
    assert skip_target(CHAPTERS, 90, 2700) == ("Skip intro", 150.0)
    assert skip_target(CHAPTERS, 600, 2700) is None
    assert skip_target(CHAPTERS, 2550, 2700) == ("Skip credits", 2600.0)
    assert skip_target([(0, "Chapter 1"), (2500, "End Credits")], 2550, 2700) == \
        ("Skip credits", 2699.0)
    assert skip_target([], 10, 100) is None
    assert skip_target(CHAPTERS, None, 100) is None
    # Words that merely start like a marker are not markers.
    assert skip_target([(0, "Operation"), (100, "Endgame")], 50, 200) is None


def test_scrub_acceleration():
    scrub = Scrubber()
    steps = [scrub.step(t * 0.1, 1) for t in range(12)]
    assert steps[:4] == [10, 10, 10, 10] and steps[4] == 30 and steps[-1] == 60
    assert scrub.step(5.0, 1) == 10  # paused long enough: reset
    assert scrub.step(5.1, -1) == -10  # direction change: reset
