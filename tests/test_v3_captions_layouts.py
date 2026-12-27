"""v3 fixes: captions never overlap, credit under headline, full_middle layout."""
import re

from clipfactory.render import captions
from clipfactory.render.layouts import video_graph


def _span(line):
    a, b = line.split(",")[1:3]
    t = lambda s: int(s.split(":")[0]) * 3600 + int(s.split(":")[1]) * 60 + float(s.split(":")[2])  # noqa: E731
    return t(a), t(b)


def test_reveal_phrases_never_overlap():
    words = [{"w": w, "s": i * 0.38, "e": i * 0.38 + 0.34} for i, w in enumerate(
        "this is about to be the fastest car decking out our coolest car with all".split())]
    ass = captions.build_ass(words, 8, mode="reveal", max_words=7)
    spans = sorted(_span(ln) for ln in ass.splitlines() if ln.startswith("Dialogue: 1"))
    assert all(spans[i][1] <= spans[i + 1][0] + 1e-6 for i in range(len(spans) - 1))


def test_credit_moves_under_headline():
    ass = captions.build_ass([], 8, credit="Credit: X", headline="Big hook here", headline_y=140)
    line = [ln for ln in ass.splitlines() if ",Credit,," in ln][0]
    assert re.search(r"\\pos\(540,240\)", line)


def test_full_middle_pads():
    f = video_graph("full_middle", 1920, 1080)
    assert "boxblur" in f and "overlay" in f  # blurred background, video centred
