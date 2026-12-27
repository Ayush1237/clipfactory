from clipfactory.stages.longscan import pick_windows


def test_picks_hot_moments_and_spreads():
    heat = [{"start_time": 3 * 3600, "end_time": 3 * 3600 + 120, "value": 1.0}]
    w = pick_windows(24 * 3600, heat, None, n=8, win=240, gap=720)
    assert len(w) == 8
    assert any(a <= 3 * 3600 + 60 <= b for a, b in w)  # the most-replayed moment is included
    assert all(b - a <= 240.1 for a, b in w)
