from clipfactory.render.layouts import game_crop, video_graph


def test_gameplay_crop_avoids_cam():
    bw, bh, bx, by = game_crop(1920, 1080, (0, 620, 640, 460), 1080 / 700)
    # crop rectangle must not intersect the cam box
    assert bx >= 640 or by + bh <= 620
    assert abs(bw / bh - 1080 / 700) < 0.02


def test_stack_has_no_blur_patch():
    g = video_graph("stack_letterbox", 1920, 1080, facebox={"x": 0, "y": 620, "w": 640, "h": 460})
    assert "boxblur" not in g
