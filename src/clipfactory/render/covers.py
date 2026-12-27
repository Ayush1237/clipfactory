"""Best-frame picker + cover images (1080x1920 Reel cover, 1280x720 YouTube thumbnail) + channel banner."""
from __future__ import annotations

import glob
import subprocess
from pathlib import Path

from ..config import ROOT


def find_font(bold: bool = True) -> str | None:
    local = sorted(glob.glob(str(ROOT / "assets" / "fonts" / "*.[ot]tf")))
    pref = [f for f in local if any(k in f.lower() for k in ("black", "extrabold", "bold"))]
    if pref or local:
        return (pref or local)[0]
    for q in ("Montserrat:bold", "Poppins:bold", "Noto Sans:bold", "DejaVu Sans:bold"):
        try:
            f = subprocess.run(["fc-match", "-f", "%{file}", q], capture_output=True, text=True).stdout.strip()
            if f and Path(f).exists():
                return f
        except FileNotFoundError:
            break
    return None


def best_frame_time(src: Path, start: float, end: float, n: int = 24) -> float:
    """Pick the sharpest, well-exposed, non-black frame (bonus for faces)."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return start + min(1.0, (end - start) / 3)
    from .layouts import _cascade
    casc = _cascade()
    cap = cv2.VideoCapture(str(src))
    best_t, best_s = start + 0.5, -1e9
    for i in range(n):
        t = start + 0.3 + (end - start - 0.6) * i / max(1, n - 1)
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            continue
        small = cv2.resize(frame, (320, int(320 * frame.shape[0] / frame.shape[1])))
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        sharp = cv2.Laplacian(gray, cv2.CV_64F).var()
        bright = gray.mean()
        contrast = gray.std()
        s = np.log1p(sharp) + contrast / 40 - abs(bright - 120) / 60
        if bright < 25:
            s -= 10
        if casc is not None and len(casc.detectMultiScale(gray, 1.2, 5, minSize=(24, 24))):
            s += 1.5
        if s > best_s:
            best_s, best_t = s, t
    cap.release()
    return best_t


def _frame(src: Path, t: float):
    import cv2
    from PIL import Image
    cap = cv2.VideoCapture(str(src))
    cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise RuntimeError("could not read frame for cover")
    return Image.fromarray(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))


def _font(path: str | None, size: int):
    from PIL import ImageFont
    if not path:
        return ImageFont.load_default()
    f = ImageFont.truetype(path, size)
    try:  # variable fonts (e.g. Montserrat[wght]) -> heaviest weight
        names = [n.decode() if isinstance(n, bytes) else n for n in f.get_variation_names()]
        for want in ("Black", "ExtraBold", "Bold"):
            if want in names:
                f.set_variation_by_name(want)
                break
    except Exception:
        pass
    return f


def _cover_fit(img, w: int, h: int):
    from PIL import ImageOps
    return ImageOps.fit(img, (w, h))


def _text(draw, xy, text, font, fill, stroke=8, anchor="la", spacing=10):
    draw.multiline_text(xy, text, font=font, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0),
                        anchor=anchor, spacing=spacing, align="center" if anchor[0] == "m" else "left")


def _wrap(text: str, width: int) -> str:
    import textwrap
    return "\n".join(textwrap.wrap(text, width=width)[:3])


GRID_TOP, GRID_BOTTOM = 240, 1680   # Instagram profile grid shows the middle 3:4 (1080x1440) of a 9:16 cover


def _fit_title(draw, text: str, font_fn, max_w: int = 960, max_lines: int = 3, start: int = 128, min_size: int = 70):
    """Biggest font size whose wrapped lines fit max_w and max_lines."""
    import textwrap
    words = text.split()
    for size in range(start, min_size - 1, -6):
        f = font_fn(size)
        for width in range(30, 5, -1):  # widest wrap that still fits = fewest, biggest lines
            lines = textwrap.wrap(text, width=width) or [""]
            if len(lines) > max_lines:
                break
            if all(draw.textlength(ln, font=f) <= max_w for ln in lines):
                return f, lines, size
    f = font_fn(min_size)
    return f, textwrap.wrap(" ".join(words), width=18)[:max_lines], min_size


def reel_cover(img, hook: str, out: Path, accent=(255, 212, 0), part: int | None = None) -> Path:
    """9:16 cover designed for the Instagram grid: title + badge inside the 3:4 safe zone, sharp frame below."""
    from PIL import ImageDraw, ImageEnhance, ImageFilter
    fpath = find_font()
    font = lambda s: _font(fpath, s)  # noqa: E731
    bg = _cover_fit(img, 1080, 1920).filter(ImageFilter.GaussianBlur(30))
    bg = ImageEnhance.Brightness(bg).enhance(0.45).convert("RGB")
    # sharp frame, slightly zoomed, in the lower half of the safe zone
    fw = 1080
    fg = img.convert("RGB").resize((fw, int(fw * img.height / img.width)))
    if fg.height > 760:
        fg = fg.crop((0, (fg.height - 760) // 2, fw, (fg.height - 760) // 2 + 760))
    fg = ImageEnhance.Contrast(ImageEnhance.Color(fg).enhance(1.25)).enhance(1.1)
    fy = 1000 - fg.height // 2 + 140
    bg.paste(fg, (0, fy))
    d = ImageDraw.Draw(bg, "RGBA")
    d.rectangle([0, fy - 6, 1080, fy], fill=accent + (255,))
    d.rectangle([0, fy + fg.height, 1080, fy + fg.height + 6], fill=accent + (255,))
    title = (hook or "").upper().strip()
    y = GRID_TOP + 60
    if part:
        bf = font(56)
        label = f"PART {part}"
        w = int(d.textlength(label, font=bf)) + 60
        d.rounded_rectangle([540 - w // 2, y, 540 + w // 2, y + 84], radius=42, fill=accent + (255,))
        d.text((540, y + 42), label, font=bf, fill=(0, 0, 0), anchor="mm")
        y += 110
    f, lines, size = _fit_title(d, title, font, max_w=980, max_lines=3)
    lh = int(size * 1.12)
    room = fy - 30 - y
    y = y + max(0, (room - lh * len(lines)) // 2)
    for i, ln in enumerate(lines):
        last = i == len(lines) - 1
        if last and len(lines) > 1 and " " not in ln:  # single last word: whole line in accent colour
            d.text((540, y), ln, font=f, fill=accent, stroke_width=9, stroke_fill=(0, 0, 0), anchor="ma")
        elif last and " " in ln:  # last word colour-popped, like the on-video headline
            head, _, tail = ln.rpartition(" ")
            wh = d.textlength(head + " ", font=f)
            wt = d.textlength(tail, font=f)
            x0 = 540 - (wh + wt) / 2
            d.text((x0, y), head + " ", font=f, fill=(255, 255, 255), stroke_width=9, stroke_fill=(0, 0, 0))
            d.text((x0 + wh, y), tail, font=f, fill=accent, stroke_width=9, stroke_fill=(0, 0, 0))
        else:
            d.text((540, y), ln, font=f, fill=(255, 255, 255), stroke_width=9, stroke_fill=(0, 0, 0), anchor="ma")
        y += lh
    out = Path(out)
    bg.save(out, quality=92)
    return out


def make_covers(src: Path, t: float, hook: str, out_dir: Path, stem: str, accent=(255, 212, 0),
                part: int | None = None) -> tuple[Path, Path]:
    from PIL import ImageDraw, ImageEnhance
    from .captions import renderable
    hook = renderable(hook)  # emoji / Devanagari would print as boxes in our font
    img = _frame(src, t)
    frames_dir = out_dir.parent / "previews"
    frames_dir.mkdir(parents=True, exist_ok=True)
    img.convert("RGB").resize((960, int(960 * img.height / img.width))).save(frames_dir / f"frame_{stem}.jpg", quality=85)
    fpath = find_font()
    font = lambda s: _font(fpath, s)  # noqa: E731
    hook_u = (hook or "").upper()
    v = reel_cover(img, hook, out_dir / f"{stem}_cover.jpg", accent=accent, part=part)

    # 16:9 thumbnail
    th = _cover_fit(img, 1280, 720)
    th = ImageEnhance.Contrast(th).enhance(1.15)
    shade = ImageDraw.Draw(th, "RGBA")
    shade.rectangle([0, 0, 760, 720], fill=(0, 0, 0, 110))
    d2 = ImageDraw.Draw(th)
    _text(d2, (50, 120), _wrap(hook_u, 12), font(96), (255, 255, 255), stroke=8)
    d2.rectangle([50, 90, 300, 104], fill=accent)
    y = out_dir / f"{stem}_thumb.jpg"
    th.convert("RGB").save(y, quality=90)
    return v, y


def from_image(image: Path, out_dir: Path, stem: str) -> tuple[Path, Path]:
    """Owner's own cover picture, used as given: fitted to 9:16 over a blurred copy of itself (no crop of the
    picture), plus a 16:9 thumbnail made the same way."""
    from PIL import Image, ImageFilter, ImageOps
    img = ImageOps.exif_transpose(Image.open(image)).convert("RGB")

    def fit(w: int, h: int):
        bg = _cover_fit(img, w, h).filter(ImageFilter.GaussianBlur(28))
        fg = img.copy()
        fg.thumbnail((w, h))
        bg.paste(fg, ((w - fg.width) // 2, (h - fg.height) // 2))
        return bg
    v = out_dir / f"{stem}_cover.jpg"
    fit(1080, 1920).save(v, quality=92)
    y = out_dir / f"{stem}_thumb.jpg"
    fit(1280, 720).save(y, quality=90)
    return v, y


def make_banner(frames: list[Path], title: str, tagline: str, out: Path, accent=(255, 212, 0)) -> Path:
    """2560x1440 banner; all text inside the 1546x423 centre safe area."""
    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter
    fpath = find_font()
    font = lambda s: _font(fpath, s)  # noqa: E731
    banner = Image.new("RGB", (2560, 1440), (12, 12, 16))
    imgs = [Image.open(f).convert("RGB") for f in frames[:3] if Path(f).exists()]
    if imgs:
        w = 2560 // len(imgs)
        for i, im in enumerate(imgs):
            banner.paste(_cover_fit(im, w, 1440), (i * w, 0))
        banner = ImageEnhance.Brightness(banner.filter(ImageFilter.GaussianBlur(6))).enhance(0.45)
    d = ImageDraw.Draw(banner)
    _text(d, (1280, 560), title.upper(), font(130), (255, 255, 255), stroke=8, anchor="ma")
    _text(d, (1280, 730), tagline, font(56), accent, stroke=4, anchor="ma")
    banner.save(out, quality=92)
    return out
