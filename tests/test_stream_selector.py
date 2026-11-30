from src.stream_badges import parse_badges
from src.stream_selector import (
    Candidate, StreamPrefs, excluded, pick, rank, recall, remember,
)

GB = 1024 ** 3


def candidate(position, index, text, size=None, addon="https://a/manifest.json", playable=True):
    return Candidate((position, index), addon, text, parse_badges(text, size), playable)


STREAMS = [
    candidate(0, 0, "Movie.2019.2160p.DV.HEVC.Atmos-AAA", 40 * GB),
    candidate(0, 1, "Movie.2019.1080p.WEB-DL.DDP5.1.x264-BBB", 4 * GB),
    candidate(1, 0, "[RD+] Movie.2019.1080p.HDR10.x265-CCC", 6 * GB, addon="https://b/manifest.json"),
    candidate(1, 1, "Movie 720p", addon="https://b/manifest.json"),
    candidate(1, 2, "Torrent only", playable=False, addon="https://b/manifest.json"),
]


def keys(items):
    return [item.key for item in items]


def test_defaults_prefer_best_quality_and_skip_unplayable():
    ranked = rank(STREAMS, StreamPrefs())
    assert ranked[0].key == (0, 0)  # 4K first with "Best available"
    assert (1, 2) not in keys(ranked)


def test_preferred_resolution_beats_higher_ones():
    prefs = StreamPrefs(resolution="1080p")
    ranked = rank(STREAMS, prefs)
    # Both 1080p streams first (the cached one wins), then 720p (below target), then 4K.
    assert keys(ranked) == [(1, 0), (0, 1), (1, 1), (0, 0)]


def test_codec_hdr_and_audio_preferences():
    assert rank(STREAMS, StreamPrefs(resolution="1080p", codec="H.264",
                                     prefer_cached=False))[0].key == (0, 1)
    # Resolution outranks HDR; among 1080p streams the HDR10 one wins.
    assert rank(STREAMS, StreamPrefs(resolution="1080p", hdr="HDR10",
                                     prefer_cached=False))[0].key == (1, 0)
    assert rank(STREAMS, StreamPrefs(audio="Atmos"))[0].key == (0, 0)
    # SDR: untagged streams count as unknown, HDR-tagged ones go last.
    sdr = StreamPrefs(resolution="1080p", hdr="SDR", prefer_cached=False)
    assert keys(rank(STREAMS, sdr))[:2] == [(0, 1), (1, 0)]


def test_size_limits_only_apply_to_known_sizes():
    prefs = StreamPrefs(min_gb=2, max_gb=8)
    assert excluded(STREAMS[0], prefs) == "larger than the maximum size"
    assert excluded(STREAMS[3], prefs) == ""  # size unknown: kept
    assert (0, 0) not in keys(rank(STREAMS, prefs))


def test_groups_and_keywords():
    prefs = StreamPrefs(excluded_groups=("aaa",), preferred_groups=("BBB",),
                        excluded_keywords=("720p",))
    ranked = rank(STREAMS, prefs)
    assert ranked[0].key == (0, 1)
    assert (0, 0) not in keys(ranked) and (1, 1) not in keys(ranked)
    assert rank(STREAMS, StreamPrefs(preferred_keywords=("web-dl",)))[0].key == (0, 1)


def test_addon_order_first():
    prefs = StreamPrefs(addon_first=True, resolution="720p")
    assert [item.key[0] for item in rank(STREAMS, prefs)][:2] == [0, 0]


def test_memory_prefers_last_working_source_and_group():
    memory = {"addon": "https://b/manifest.json", "group": "CCC"}
    assert rank(STREAMS, StreamPrefs(), memory)[0].key == (1, 0)
    assert rank(STREAMS, StreamPrefs(remember=False), memory)[0].key == (0, 0)


def test_pick_never_repeats_a_tried_stream():
    tried = set()
    order = []
    while (item := pick(STREAMS, StreamPrefs(), None, tried)) is not None:
        order.append(item.key)
        tried.add(item.key)
    assert len(order) == len(set(order)) == 4


def test_prefs_load_and_cycle():
    assert StreamPrefs.load({"mode": "Turbo", "resolution": 9, "wait_s": 1}) == StreamPrefs()
    prefs = StreamPrefs.load({"mode": "Automatic", "excluded_groups": "a, b,,a",
                              "max_gb": 15})
    assert prefs.automatic and prefs.excluded_groups == ("a", "b") and prefs.max_gb == 15
    assert StreamPrefs.load(prefs.dump()) == prefs
    assert StreamPrefs().cycled("mode").mode == "Automatic"
    assert StreamPrefs().cycled("mode").cycled("mode").mode == "Manual"
    assert StreamPrefs(resolution="720p").cycled("resolution").resolution == "Best available"


def test_memory_store_is_capped_and_recalled():
    stored = {}
    for number in range(305):
        stored = remember(stored, "series", f"tt{number}", STREAMS[1], "label")
    assert len(stored) == 300 and "series:tt0" not in stored
    assert recall(stored, "series", "tt304") == {
        "addon": "https://a/manifest.json", "group": "BBB", "label": "label"}
    assert recall(None, "movie", "x") is None
