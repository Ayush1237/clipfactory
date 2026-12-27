"""In-house colour grading, built the way an editor grades in Premiere's Lumetri panel or Photoshop:

  1. Basic correction ("Auto" in Lumetri): white balance, exposure, black/white points, measured per clip
  2. Creative look: tone curve (S-curve contrast, highlight/shadow recovery, soft highlight roll-off),
     temperature/tint, vibrance + saturation, teal & orange separation, split toning, film fade
  3. Finishing (fx.py): bloom/glow, film grain, vignette, directional motion blur on transitions

Steps 1+2 are baked into ONE 3D LUT (.cube) per clip with numpy, so ffmpeg grades a frame with a single table
lookup (lut3d, tetrahedral). No paid LUT packs, no licences. Your own .cube files (for example the free ones from
Uppbeat/FilterGrade) can be dropped into assets/luts/ and named in config (v2.looks.custom) to replace a look.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

SIZE = 25  # 25^3 grid: visually identical to 33^3 for 8-bit video, 2.4x smaller file

# name -> Lumetri-style controls (0 = neutral). Values tuned on GTA/gaming footage.
LOOKS: dict[str, dict] = {
    # fights / skill / clutch: crunchy contrast, rich but not neon colour, cool shadows, warm highlights
    "gamer_punch": {"exposure": 0.04, "contrast": 0.30, "highlights": -0.18, "shadows": 0.06, "sat": 1.12,
                    "vibrance": 0.35, "split": (212, 0.07, 38, 0.05), "teal_orange": 0.25, "rolloff": 0.82},
    # story / mission: Hollywood teal & orange, gentle film fade, highlight roll-off
    "blockbuster": {"contrast": 0.24, "highlights": -0.22, "shadows": 0.04, "temp": 0.08, "sat": 1.02,
                    "vibrance": 0.22, "split": (195, 0.11, 32, 0.08), "teal_orange": 0.6, "fade": 0.025,
                    "rolloff": 0.78},
    # cutscene-heavy story: warm film stock (Kodak-ish), lifted blacks, softer saturation
    "film_warm": {"contrast": 0.18, "highlights": -0.25, "shadows": 0.08, "temp": 0.22, "tint": 0.03,
                  "sat": 0.94, "vibrance": 0.15, "split": (200, 0.09, 42, 0.09), "fade": 0.04, "rolloff": 0.75},
    # rage / fail drama: bleach bypass (silvery, harsh, desaturated)
    "bleach": {"contrast": 0.38, "highlights": -0.12, "sat": 0.62, "vibrance": 0.0, "split": (210, 0.05, 0, 0),
               "rolloff": 0.85},
    # funny / wholesome / reaction: bright, warm, friendly pop
    "warm_pop": {"exposure": 0.08, "contrast": 0.14, "highlights": -0.10, "shadows": 0.10, "temp": 0.28,
                 "sat": 1.10, "vibrance": 0.30, "split": (0, 0, 40, 0.05), "rolloff": 0.85},
    # dark / night scenes (auto-picked when a clip is dark): open the shadows, neon blue-magenta
    "neon_night": {"exposure": 0.18, "contrast": 0.16, "shadows": 0.22, "highlights": -0.08, "sat": 1.08,
                   "vibrance": 0.40, "split": (235, 0.12, 315, 0.07), "rolloff": 0.8},
    # neutral but vivid (compilations, unknown types)
    "clean_vivid": {"contrast": 0.12, "highlights": -0.10, "shadows": 0.04, "sat": 1.04, "vibrance": 0.25,
                    "rolloff": 0.88},
}

TYPE_LOOK = {"fight": "gamer_punch", "skill": "gamer_punch", "rage": "bleach", "fail": "bleach",
             "funny": "warm_pop", "wholesome": "warm_pop", "reaction": "warm_pop", "story": "blockbuster",
             "mission": "blockbuster", "compilation": "clean_vivid", "other": "clean_vivid"}


# ----------------------------------------------------------------------------------------------- colour math
def _luma(rgb):
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


def _rgb2hsv(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx, mn = rgb.max(-1), rgb.min(-1)
    d = mx - mn
    h = np.zeros_like(mx)
    m = d > 1e-6
    rr = m & (mx == r)
    gg = m & (mx == g) & ~rr
    bb = m & ~rr & ~gg
    h[rr] = ((g - b)[rr] / d[rr]) % 6
    h[gg] = (b - r)[gg] / d[gg] + 2
    h[bb] = (r - g)[bb] / d[bb] + 4
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0)
    return np.stack([h * 60.0, s, mx], -1)


def _hsv2rgb(hsv):
    h, s, v = hsv[..., 0] / 60.0 % 6, hsv[..., 1], hsv[..., 2]
    c = v * s
    x = c * (1 - np.abs(h % 2 - 1))
    z = np.zeros_like(h)
    i = np.floor(h).astype(int)
    r = np.choose(i, [c, x, z, z, x, c])
    g = np.choose(i, [x, c, c, x, z, z])
    b = np.choose(i, [z, z, x, c, c, x])
    return np.stack([r, g, b], -1) + (v - c)[..., None]


def _hue_rgb(deg: float) -> np.ndarray:
    return _hsv2rgb(np.array([[deg, 1.0, 1.0]]))[0]


def _hue_weight(h, centre, width):
    d = np.abs((h - centre + 180) % 360 - 180)
    return np.clip(1 - d / width, 0, 1) ** 2


def apply(rgb: np.ndarray, look: dict, corr: dict | None = None) -> np.ndarray:
    """rgb: (...,3) floats 0..1 (display-referred). Returns graded rgb 0..1."""
    x = rgb.astype(np.float64).copy()
    corr = corr or {}
    # 1) basic correction: white balance gains, black/white point, exposure
    x = x * np.asarray(corr.get("wb", (1.0, 1.0, 1.0)))
    bp, wp = corr.get("black", 0.0), corr.get("white", 1.0)
    x = (x - bp) / max(1e-3, wp - bp)
    x = x * 2 ** (corr.get("exposure", 0.0) + look.get("exposure", 0.0))
    # 2) temperature / tint
    t, tn = look.get("temp", 0.0), look.get("tint", 0.0)
    x = x * np.array([1 + 0.09 * t, 1 - 0.04 * tn, 1 - 0.11 * t])
    # 3) highlight roll-off (soft shoulder instead of hard clipping)
    k = look.get("rolloff", 0.85)
    hi = x > k
    x = np.where(hi, k + (1 - k) * np.tanh((x - k) / (1 - k)), x)
    x = np.clip(x, 0, 1)
    # 4) tone: shadows / highlights recovery, S-curve contrast around mid-grey
    sh, hl, c = look.get("shadows", 0.0), look.get("highlights", 0.0), look.get("contrast", 0.0)
    x = x + sh * 2.2 * x * (1 - x) ** 2 + hl * 2.2 * x ** 2 * (1 - x)
    p = 0.45
    x = x + c * (x - p) * 4 * x * (1 - x)
    x = np.clip(x, 0, 1)
    # 5) vibrance (boost dull colours more than already-saturated ones) + saturation
    L = _luma(x)[..., None]
    sat_now = (x.max(-1) - x.min(-1))[..., None]
    f = look.get("sat", 1.0) * (1 + look.get("vibrance", 0.0) * (1 - sat_now) ** 2)
    x = np.clip(L + (x - L) * f, 0, 1)
    # 6) teal & orange separation: greens/cyans/blues -> teal, reds/yellows -> orange (protects skin tones)
    to = look.get("teal_orange", 0.0)
    if to:
        hsv = _rgb2hsv(x)
        h = hsv[..., 0]
        w_teal = _hue_weight(h, 175, 75)
        w_or = _hue_weight(h, 30, 30)
        dh = ((185 - h + 180) % 360 - 180) * 0.45 * to * w_teal + ((28 - h + 180) % 360 - 180) * 0.35 * to * w_or
        hsv[..., 0] = (h + dh) % 360
        hsv[..., 1] = np.clip(hsv[..., 1] * (1 + 0.18 * to * w_or), 0, 1)
        x = np.clip(_hsv2rgb(hsv), 0, 1)
    # 7) split toning: tint shadows and highlights with different hues
    s_h, s_s, h_h, h_s = look.get("split", (0, 0, 0, 0))
    L = _luma(x)[..., None]
    if s_s:
        x = x + (_hue_rgb(s_h) - 0.5) * s_s * (1 - L) ** 2 * 0.9
    if h_s:
        x = x + (_hue_rgb(h_h) - 0.5) * h_s * L ** 2 * 0.9
    # 8) film fade (matte blacks)
    fd = look.get("fade", 0.0)
    x = fd + x * (1 - fd)
    return np.clip(x, 0, 1)


# ----------------------------------------------------------------------------------------------- per clip
def measure(video: Path, samples: int = 8) -> dict:
    """Lumetri-'Auto'-style correction from a few frames: grey-world white balance (partial), black/white points,
    exposure towards a healthy mid-grey. Gentle on purpose: games have stylised colour we should not 'fix'."""
    import cv2
    cap = cv2.VideoCapture(str(video))
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    frames = []
    for i in range(samples):
        if n > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int((i + 0.5) * n / samples))
        ok, fr = cap.read()
        if ok and fr is not None:
            frames.append(cv2.resize(fr, (160, 90))[..., ::-1] / 255.0)
    cap.release()
    if not frames:
        return {}
    px = np.concatenate([f.reshape(-1, 3) for f in frames])
    L = _luma(px)
    lo, hi, mean = float(np.percentile(L, 0.5)), float(np.percentile(L, 99.5)), float(L.mean())
    means = px.mean(0)
    grey = float(means.mean())
    wb = tuple(float(np.clip(1 + 0.35 * (grey / max(m, 1e-3) - 1), 0.9, 1.1)) for m in means)
    black = float(np.clip(lo - 0.01, 0, 0.06))
    white = float(np.clip(hi + 0.02, 0.85, 1.0))
    mid = (mean - black) / max(1e-3, white - black)
    exposure = float(np.clip(math.log2(0.40 / max(mid, 0.05)) * 0.5, -0.4, 0.6)) if mid < 0.30 or mid > 0.55 else 0.0
    return {"wb": wb, "black": black, "white": white, "exposure": exposure, "mean": mean,
            "dark": mean < 0.17}


def choose(kind: str, corr: dict, override: str | None = None) -> str:
    if override and override in LOOKS:
        return override
    if corr.get("dark") and kind not in ("rage", "fail"):
        return "neon_night"
    return TYPE_LOOK.get(kind, "clean_vivid")


def write_cube(path: Path, look: dict, corr: dict | None = None, size: int = SIZE, strength: float = 1.0) -> Path:
    """Bake correction + look into a .cube file (R fastest, as the format requires)."""
    g = np.linspace(0, 1, size)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    rgb = np.stack([r, gg, b], -1).reshape(-1, 3)
    out = apply(rgb, look, corr)
    if strength < 1.0:  # "opacity" of the look over the corrected image
        base = apply(rgb, {}, corr)
        out = base + (out - base) * strength
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f"TITLE \"clipfactory\"", f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0 0 0", "DOMAIN_MAX 1 1 1"]
    lines += [f"{v[0]:.5f} {v[1]:.5f} {v[2]:.5f}" for v in out]
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def lut_for_clip(video: Path, kind: str, out: Path, custom: dict | None = None, override: str | None = None,
                 strength: float = 1.0) -> tuple[Path, str, dict]:
    """Returns (cube path, look name, measured correction). A custom .cube for this look wins if configured."""
    corr = measure(video)
    name = choose(kind, corr, override)
    if custom and custom.get(name) and Path(custom[name]).exists():
        return Path(custom[name]), name, corr
    return write_cube(out, LOOKS[name], corr, strength=strength), name, corr
