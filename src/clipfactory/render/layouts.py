"""9:16 layouts as ffmpeg filtergraph snippets ending in [v0]. Output is 1080x1920."""
from __future__ import annotations

from pathlib import Path

W, H = 1080, 1920
LAYOUTS = ("blur_fill", "center_crop", "facecam_split", "stack_letterbox", "full_middle", "focus_pan")


def _even(x: float) -> int:
    return int(round(x / 2)) * 2


def game_crop(sw: int, sh: int, box: tuple[int, int, int, int], aspect: float) -> tuple[int, int, int, int]:
    """Largest crop of the gameplay with the given aspect that avoids the cam box (x, y, w, h).
    Tries the free areas above / below / left / right of the cam, keeps the biggest, centred toward the frame centre.
    If every option is tiny (cam in the middle), falls back to a plain centre crop."""
    x, y, w, h = box
    free = [(0, 0, sw, y), (0, y + h, sw, sh - y - h), (0, 0, x, sh), (x + w, 0, sw - x - w, sh)]
    best = None
    for fx, fy, fw, fh in free:
        if fw <= 0 or fh <= 0:
            continue
        cw = min(fw, fh * aspect)
        chh = cw / aspect
        area = cw * chh
        if best is None or area > best[0]:
            cx = min(max(fx, sw / 2 - cw / 2), fx + fw - cw)
            cy = min(max(fy, sh / 2 - chh / 2), fy + fh - chh)
            best = (area, cw, chh, cx, cy)
    if best is None or best[0] < 0.30 * sw * sh:
        cw = min(sw, sh * aspect)
        return _even(cw), _even(cw / aspect), _even((sw - cw) / 2), _even((sh - cw / aspect) / 2)
    _, cw, chh, cx, cy = best
    return _even(cw), _even(chh), max(0, _even(cx)), max(0, _even(cy))


def punch_zoom(punches: list[float] | None, w: int, h: int, amount: float = 0.14, hold: float = 0.7) -> str:
    """Quick punch-in zoom at each time in `punches` (reaction moments).
    Per-frame scale + centre crop (keeps timestamps and memory flat; zoompan used 6 GB on tall frames)."""
    if not punches:
        return ""
    terms = "+".join(f"between(t,{t:.2f},{t + hold:.2f})*min(1,(t-{t:.2f})/0.08)" for t in punches)
    z = f"(1+{amount}*min(1,{terms}))"
    return f",scale=w='trunc({w}*{z}/2)*2':h='trunc({h}*{z}/2)*2':eval=frame,crop={w}:{h}"


def pan_expr(keys: list[tuple[float, float]], scaled_w: int) -> str:
    """Piecewise-linear crop x(t) through keyframes [(t, centre_x 0..1)], clamped inside the frame."""
    maxx = max(0, scaled_w - W)
    pts = [(t, min(maxx, max(0.0, c * scaled_w - W / 2))) for t, c in keys] or [(0.0, maxx / 2)]
    if len(pts) == 1:
        return f"{pts[0][1]:.1f}"
    expr = f"{pts[-1][1]:.1f}"
    for (t0, x0), (t1, x1) in reversed(list(zip(pts, pts[1:]))):
        seg = f"{x0:.1f}+({x1 - x0:.1f})*(t-{t0:.2f})/{max(t1 - t0, 0.01):.2f}"
        expr = f"if(lt(t,{t1:.2f}),{seg},{expr})"
    return f"if(lt(t,{pts[0][0]:.2f}),{pts[0][1]:.1f},{expr})"


def video_graph(layout: str, sw: int, sh: int, zoom: float = 1.0, facebox: dict | None = None,
                punches: list[float] | None = None, pan: list | None = None) -> str:
    if layout == "focus_pan":
        # 9:16 crop that follows the main subject (keyframed camera pan) + punch zooms
        hh = _even(H * zoom)
        sw2 = _even(sw * hh / sh)
        return (f"[0:v]scale={sw2}:{hh},crop={W}:{H}:x='{pan_expr(pan or [], sw2)}':y={(hh - H) // 2}"
                f"{punch_zoom(punches, W, H)}[v0]")
    if layout == "stack_letterbox":
        # Reference style: black bars, streamer cam on top, gameplay below, thin seam where captions sit.
        ph, y0 = 700, 300   # top 300px = headline zone (below Instagram's tabs); seam (captions) at y=1000
        g = ["[0:v]fps=30,split=2[cam][game]"]
        if facebox:
            fx, fy, fw, fh = (int(facebox[k]) for k in ("x", "y", "w", "h"))
            cw, ch = min(sw, _even(fw)), min(sh, _even(fh))
            cx, cy = max(0, min(sw - cw, fx)), max(0, min(sh - ch, fy))
            cam = f"crop={cw}:{ch}:{cx}:{cy},"
        else:  # no facecam: top panel = tight centre crop of the action
            cw = min(sw, _even(sh * 0.6 * W / ph)); ch = min(sh, _even(sh * 0.6))
            cam = f"crop={cw}:{ch}:{(sw - cw) // 2}:{(sh - ch) // 2},"
        gw = min(sw, _even(sh * W / ph)); gx = (sw - gw) // 2
        g.append(f"[cam]{cam}scale={W}:{ph}:force_original_aspect_ratio=increase,crop={W}:{ph}"
                 f"{punch_zoom(punches, W, ph)}[top]")
        if facebox:  # cam is already on top: zoom the gameplay to a region that doesn't include the cam
            bw, bh, bx, by = game_crop(sw, sh, (cx, cy, cw, ch), W / ph)
            g.append(f"[game]crop={bw}:{bh}:{bx}:{by},scale={W}:{ph}[bot]")
        else:
            g.append(f"[game]crop={gw}:{sh}:{gx}:0,scale={W}:{ph}[bot]")
        g.append(f"[top][bot]vstack=inputs=2,pad={W}:{H}:0:{y0}:black,"
                 f"drawbox=x=0:y={y0 + ph - 2}:w={W}:h=4:color=white@0.85:t=fill[v0]")
        return ";".join(g)
    if layout == "full_middle":
        # whole original frame in the middle on black, headline above, captions below
        fw = _even(W * zoom)
        fh = _even(fw * sh / sw)
        crop = f",crop={W}:{fh}" if fw > W else ""
        # background = same video, blurred + darkened (so headline/captions stay readable)
        return (f"[0:v]split=2[bgs][fgs];"
                f"[bgs]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:3,"
                f"eq=brightness=-0.22:saturation=0.85[bg];"
                f"[fgs]scale={fw}:{fh}{crop}{punch_zoom(punches, min(fw, W), fh)}[fg];"
                f"[bg][fg]overlay=(W-w)/2:{max(0, (H - fh) // 2)}[v0]")
    if layout == "center_crop":
        h = _even(H * zoom)
        return f"[0:v]scale=-2:{h},crop={W}:{H}[v0]"
    if layout == "facecam_split" and facebox:
        top_h, bot_h = 768, H - 768
        fx, fy, fw, fh = (int(facebox[k]) for k in ("x", "y", "w", "h"))
        cw = min(sw, _even(fw)); ch = min(sh, _even(fh))
        cx = max(0, min(sw - cw, fx)); cy = max(0, min(sh - ch, fy))
        gw = min(sw, _even(sh * W / bot_h / zoom)); gh = min(sh, _even(sh / zoom))
        gx = (sw - gw) // 2; gy = (sh - gh) // 2
        return (f"[0:v]split=2[cam][game];"
                f"[cam]crop={cw}:{ch}:{cx}:{cy},scale={W}:{top_h}:force_original_aspect_ratio=increase,"
                f"crop={W}:{top_h}[top];"
                f"[game]crop={gw}:{gh}:{gx}:{gy},scale={W}:{bot_h}:force_original_aspect_ratio=increase,"
                f"crop={W}:{bot_h}[bot];[top][bot]vstack=inputs=2[v0]")
    # blur_fill (default)
    fw = _even(W * zoom)
    fh = _even(fw * sh / sw)
    crop = f",crop={W}:{fh}" if fw > W else ""
    y = max(0, int(H * 0.42 - fh / 2))
    return (f"[0:v]split=2[bgs][fgs];"
            f"[bgs]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=20:2,"
            f"eq=brightness=-0.08[bg];"
            f"[fgs]scale={fw}:{fh}{crop}{punch_zoom(punches, min(fw, W), fh)}[fg];[bg][fg]overlay=(W-w)/2:{y}[v0]")


def _cascade():
    try:
        import cv2
    except ImportError:
        return None
    base = getattr(getattr(cv2, "data", None), "haarcascades", "") or ""
    p = Path(base) / "haarcascade_frontalface_default.xml"
    if not p.exists():
        return None
    c = cv2.CascadeClassifier(str(p))
    return None if c.empty() else c


def facecam_box(src: Path, start: float, end: float, samples: int = 8) -> dict | None:
    """Detect a streamer facecam that stays in one corner. Returns an expanded crop box or None."""
    casc = _cascade()
    if casc is None:
        return None
    import cv2
    cap = cv2.VideoCapture(str(src))
    sw = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1
    sh = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1
    boxes = []
    for i in range(samples):
        t = start + (end - start) * (i + 0.5) / samples
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = casc.detectMultiScale(gray, 1.15, 5, minSize=(int(sw * 0.03), int(sw * 0.03)))
        for (x, y, w, h) in faces:
            cxr = (x + w / 2) / sw
            if (cxr < 0.35 or cxr > 0.65) and w < sw * 0.25:
                boxes.append((x, y, w, h))
                break
    cap.release()
    if len(boxes) < max(3, samples // 2):
        return None
    xs = sorted(b[0] for b in boxes); ys = sorted(b[1] for b in boxes)
    ws = sorted(b[2] for b in boxes); hs = sorted(b[3] for b in boxes)
    x, y, w, h = xs[len(xs) // 2], ys[len(ys) // 2], ws[len(ws) // 2], hs[len(hs) // 2]
    cw, ch = w * 3.2, h * 2.6
    return {"x": max(0, x + w / 2 - cw / 2), "y": max(0, y + h / 2 - ch / 2), "w": cw, "h": ch}


def center_face_ratio(src: Path, start: float, end: float) -> float:
    """Fraction of samples with a large centred face (talking head -> center_crop)."""
    casc = _cascade()
    if casc is None:
        return 0.0
    import cv2
    cap = cv2.VideoCapture(str(src))
    sw = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1
    hits = 0
    for i in range(6):
        cap.set(cv2.CAP_PROP_POS_MSEC, (start + (end - start) * (i + 0.5) / 6) * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        faces = casc.detectMultiScale(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), 1.15, 5,
                                      minSize=(int(sw * 0.08), int(sw * 0.08)))
        if any(0.3 < (x + w / 2) / sw < 0.7 for (x, y, w, h) in faces):
            hits += 1
    cap.release()
    return hits / 6


def choose_framing(src: Path, start: float, end: float, samples: int = 12, wide_spread: float = 0.22) -> dict:
    """Decide per clip: 'full' (whole screen matters -> full view + blurred bg) or 'focus' (one main subject ->
    9:16 crop that pans with it). Uses motion between frame pairs + big centred faces. Free, ~1-2 s per clip."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return {"mode": "full", "keys": [], "reason": "opencv missing"}
    casc = _cascade()
    cap = cv2.VideoCapture(str(src))
    sw = cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1
    sh = cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1
    if sh > sw:  # already vertical: nothing to reframe
        cap.release()
        return {"mode": "full", "keys": [], "reason": "vertical source"}

    def gray_at(t):
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if not ok:
            return None
        return cv2.cvtColor(cv2.resize(fr, (320, int(320 * sh / sw))), cv2.COLOR_BGR2GRAY)

    keys, spreads, activity = [], [], []
    dur = max(end - start, 0.5)
    for i in range(samples):
        t = start + dur * (i + 0.5) / samples
        a, b = gray_at(t), gray_at(t + 0.2)
        if a is None or b is None:
            continue
        h, w = a.shape
        target = None
        if casc is not None:
            faces = [f for f in casc.detectMultiScale(a, 1.15, 5, minSize=(int(w * 0.10), int(w * 0.10)))
                     if 0.25 < (f[0] + f[2] / 2) / w < 0.75]  # big + not a corner facecam
            if len(faces):
                x, y, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                target = (x + fw / 2) / w
        diff = cv2.GaussianBlur(cv2.absdiff(a, b), (5, 5), 0)
        diff[: int(h * 0.08)] = 0
        diff[int(h * 0.90):] = 0  # ignore HUD bars
        ys, xs = np.nonzero(diff > 25)
        act = len(xs) / diff.size
        activity.append(act)
        if act > 0.004:
            wts = diff[ys, xs].astype(float)
            cx = float(np.average(xs, weights=wts)) / w
            spreads.append(float(np.sqrt(np.average((xs / w - cx) ** 2, weights=wts))))
            target = target if target is not None else cx
        if target is not None:
            keys.append((round(t - start, 2), target))
    cap.release()
    if len(keys) < max(3, samples // 3):
        return {"mode": "full", "keys": [], "reason": "no clear subject"}
    spread = float(np.median(spreads)) if spreads else 1.0
    if spread > wide_spread or float(np.median(activity)) > 0.35:
        return {"mode": "full", "keys": [], "reason": f"wide action (spread {spread:.2f})", "spread": round(spread, 3)}
    # smooth + limit pan speed so the camera glides instead of jumping
    xs = [k[1] for k in keys]
    sm = [sum(xs[max(0, i - 1): i + 2]) / len(xs[max(0, i - 1): i + 2]) for i in range(len(xs))]
    out, prev_t, prev_x = [], None, None
    for (t, _), x in zip(keys, sm):
        if prev_x is not None:
            step = 0.12 * max(t - prev_t, 0.01)  # max 12% of the frame width per second
            x = min(prev_x + step, max(prev_x - step, x))
        out.append((t, round(x, 3)))
        prev_t, prev_x = t, x
    return {"mode": "focus", "keys": out, "reason": f"main subject (spread {spread:.2f})", "spread": round(spread, 3)}
