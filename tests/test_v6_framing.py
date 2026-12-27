from clipfactory.render.layouts import pan_expr, punch_zoom, video_graph


def test_pan_expression_clamped_and_piecewise():
    e = pan_expr([(0.0, 0.0), (2.0, 0.5), (4.0, 1.0)], 3414)
    assert e.startswith("if(lt(t,0.00)") and "2334.0" in e  # right edge clamped to 3414-1080


def test_punch_zoom_uses_per_frame_scale_not_zoompan():
    z = punch_zoom([2.0], 1080, 1920)
    assert "eval=frame" in z and "zoompan" not in z


def test_focus_pan_graph():
    g = video_graph("focus_pan", 1920, 1080, pan=[(0.0, 0.3), (3.0, 0.6)], punches=[1.0])
    assert "crop=1080:1920:x='" in g and g.endswith("[v0]")
