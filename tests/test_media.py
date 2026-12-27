"""Media tests with real ffmpeg on the generated fixture (run scripts/make_fixture.py first)."""
from pathlib import Path

import pytest

from clipfactory.render.captions import build_ass
from clipfactory.render.engine import RenderJob, render
from clipfactory.services import ffmpeg
from clipfactory.stages.qa import check

FIX = Path(__file__).parent / "fixtures" / "sample_16x9.mp4"
pytestmark = pytest.mark.skipif(not FIX.exists(), reason="run scripts/make_fixture.py")


def test_loudness_peaks_found():
    series = ffmpeg.loudness_series(FIX, step=0.5)
    loudest = max(series, key=lambda x: x[1])[0]
    assert 2.5 <= loudest <= 4.5 or 6.5 <= loudest <= 8.5


@pytest.mark.parametrize("layout", ["blur_fill", "center_crop"])
def test_render_vertical_with_captions(tmp_path, layout):
    words = [{"w": w, "s": i * 0.4 + 0.3, "e": i * 0.4 + 0.6} for i, w in enumerate("yeh dekho kya hua bhai".split())]
    ass = tmp_path / "c.ass"
    ass.write_text(build_ass(words, 8, hook="Test hook", credit="Credit: X"))
    out = render(RenderJob(src=FIX, start=1, dur=8, out=tmp_path / "o.mp4", layout=layout, ass=ass,
                           preset="ultrafast"))
    info = ffmpeg.probe(out)
    v = ffmpeg.video_stream(info)
    assert (v["width"], v["height"]) == (1080, 1920)
    assert abs(float(info["format"]["duration"]) - 8) < 0.2
    assert abs(ffmpeg.integrated_loudness(out) + 14) < 2.5
    assert check(out, 59) == []
