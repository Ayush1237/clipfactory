"""Video FX as ffmpeg filter snippets: colour grades, camera shake, flash + RGB-glitch transitions.
All operate on the finished 1080x1920 frame (after the layout)."""
from __future__ import annotations

W, H = 1080, 1920

GRADES = {
    # fights / skill: hard contrast, saturated, sharp, dark corners
    "punch": "eq=contrast=1.14:saturation=1.38:gamma=0.97,unsharp=5:5:0.6,vignette=angle=PI/5",
    # comedy / wholesome: bright, warm, friendly
    "warm": "eq=contrast=1.06:saturation=1.25:brightness=0.015,colorbalance=rm=0.05:bm=-0.04,unsharp=5:5:0.4",
    # story / missions: teal shadows + warm highlights (movie look)
    "cinema": "colorbalance=rs=-0.06:bs=0.07:rh=0.07:bh=-0.06,eq=contrast=1.08:saturation=1.12,"
              "vignette=angle=PI/4.5",
    "cool": "colorbalance=bs=0.06:bm=0.04,eq=contrast=1.08:saturation=1.1",
    "clean": "eq=contrast=1.06:saturation=1.15,unsharp=5:5:0.4",
}


def grade(name: str | None) -> str:
    return GRADES.get(name or "clean", GRADES["clean"])


def _between_sum(times: list[float], width: float) -> str:
    return "+".join(f"between(t,{t:.2f},{t + width:.2f})" for t in times) or "0"


def shake(times: list[float], amp: float = 16.0, length: float = 0.45) -> str:
    """Decaying camera shake starting at each time. Frame is scaled 4% so the shake never shows edges."""
    if not times:
        return ""
    sw, sh = 1124, 1998
    bx, by = (sw - W) // 2, (sh - H) // 2
    xs = "+".join(f"{amp:.0f}*sin((t-{t:.2f})*71)*exp(-(t-{t:.2f})*9)*between(t,{t:.2f},{t + length:.2f})"
                  for t in times)
    ys = "+".join(f"{amp * 0.8:.0f}*cos((t-{t:.2f})*53)*exp(-(t-{t:.2f})*9)*between(t,{t:.2f},{t + length:.2f})"
                  for t in times)
    return f"scale={sw}:{sh},crop={W}:{H}:x='{bx}+({xs})':y='{by}+({ys})'"


def flashes(times: list[float], alpha: float = 0.6, length: float = 0.08) -> list[str]:
    return [f"drawbox=x=0:y=0:w=iw:h=ih:color=white@{alpha}:t=fill:enable='between(t,{t:.2f},{t + length:.2f})'"
            for t in times]


def glitch(times: list[float], length: float = 0.18) -> list[str]:
    """RGB split + grain burst around each time (transition / teaser cut)."""
    if not times:
        return []
    en = _between_sum([max(0.0, t - length / 2) for t in times], length)
    return [f"rgbashift=rh=-14:bh=14:gv=6:enable='{en}'", f"noise=alls=45:allf=t:enable='{en}'"]


def slowmo_tint(windows: list[tuple[float, float]]) -> list[str]:
    """Slight contrast lift while in slow motion so viewers feel the moment."""
    if not windows:
        return []
    en = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in windows)
    return [f"eq=contrast=1.08:saturation=1.15:enable='{en}'"]


# ----------------------------------------------------------------------------- finishing ("Premiere" polish)
def lut(path, colour_matrix: str = "bt709") -> list[str]:
    """Apply a .cube colour grade in RGB with an explicit BT.709 round-trip (YouTube/stream sources are 709;
    an implicit conversion would use 601 and shift reds/greens)."""
    from ..services import ffmpeg
    p = ffmpeg.esc_filter_path(path)
    return [f"scale=in_color_matrix={colour_matrix}:in_range=tv,format=gbrp",
            f"lut3d=file='{p}':interp=tetrahedral",
            f"scale=out_color_matrix={colour_matrix}:out_range=tv,format=yuv420p"]


def sharpen(amount: float) -> list[str]:
    """Lumetri 'Sharpen' / Photoshop 'Unsharp mask' (luma only so colour edges don't ring)."""
    return [f"unsharp=lx=5:ly=5:la={amount:.2f}:cx=3:cy=3:ca=0"] if amount > 0 else []


def vignette(strength: str | None) -> list[str]:
    return {"light": ["vignette=angle=PI/6"], "medium": ["vignette=angle=PI/5"],
            "strong": ["vignette=angle=PI/4"]}.get(strength or "", [])


def grain(strength: int) -> list[str]:
    """Moving film grain on brightness only (Premiere 'Noise' / film emulation)."""
    return [f"noise=c0s={int(strength)}:c0f=t"] if strength and strength > 0 else []


def whip(times: list[float], radius: int = 34, length: float = 0.14) -> list[str]:
    """Whip transition on cuts: a short burst of horizontal directional motion blur + slight colour fringe,
    centred on the cut, so jump cuts feel like fast camera moves instead of skips."""
    if not times:
        return []
    en = _between_sum([max(0.0, t - length / 2) for t in times], length)
    return [f"dblur=angle=0:radius={radius}:enable='{en}'", f"rgbashift=rh=-5:bh=5:enable='{en}'"]


def chroma_hit(times: list[float], length: float = 0.12) -> list[str]:
    """Chromatic-aberration hit on impacts (lens 'fringe' when the punch lands)."""
    if not times:
        return []
    en = _between_sum(times, length)
    return [f"rgbashift=rh=-9:bh=9:rv=-3:bv=3:enable='{en}'"]


def bloom_graph(src: str, dst: str, amount: float) -> str:
    """Photoshop-style glow: isolate highlights, blur them wide, 'Screen' them back over the picture.
    Done at quarter resolution (fast) and on brightness only, so colours stay true."""
    if amount <= 0:
        return f"[{src}]null[{dst}]"
    return (f"[{src}]split=2[{dst}_a][{dst}_b];"
            f"[{dst}_a]scale=in_color_matrix=bt709:in_range=tv,format=gbrp[{dst}_o];"
            f"[{dst}_b]scale=270:480:in_color_matrix=bt709:in_range=tv,format=gbrp,"
            f"colorlevels=rimin=0.58:gimin=0.58:bimin=0.58,gblur=sigma=9,scale=1080:1920,format=gbrp[{dst}_g];"
            f"[{dst}_o][{dst}_g]blend=all_mode=screen:all_opacity={amount:.2f},"
            f"scale=out_color_matrix=bt709:out_range=tv,format=yuv420p[{dst}]")
