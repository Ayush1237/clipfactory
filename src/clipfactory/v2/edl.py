"""Edit decision list -> one intermediate "cut" file whose timeline == the final reel timeline.

Handles: multiple source ranges (compilations), cold-open teaser (flash-forward to the peak), slow motion on the
peak, and dead-air removal (jump cuts over silences). Captions are transcribed FROM this cut, so they always match
the voice in the final video, whatever got cut or slowed."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..services import ffmpeg


@dataclass
class Piece:
    src_i: int           # which range/input
    a: float             # seconds relative to that input
    b: float
    speed: float = 1.0
    tag: str = "main"    # main | teaser | slowmo

    @property
    def out_len(self) -> float:
        return (self.b - self.a) / self.speed


@dataclass
class Cut:
    path: Path
    dur: float
    joins: list = field(default_factory=list)       # [(t_out, kind)] kind: teaser|range|jump
    teaser_end: float | None = None
    slowmo: list = field(default_factory=list)      # [(t0_out, t1_out)]
    peak: float | None = None                       # output time of the main peak
    range_starts: list = field(default_factory=list)  # output time each source range starts (compilation labels)
    pieces: list = field(default_factory=list)


def silences(src: Path, a: float, b: float, noise_db: float = -35.0, min_len: float = 0.7) -> list[tuple[float, float]]:
    """Silent stretches inside [a, b] (relative to a)."""
    try:
        out = ffmpeg.analyze(["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", src, "-vn",
                              "-af", f"silencedetect=n={noise_db}dB:d={min_len}"])
    except ffmpeg.FFmpegError:
        return []
    st = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", out)]
    en = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", out)]
    if len(en) < len(st):
        en.append(b - a)
    return [(max(0.0, s), e) for s, e in zip(st, en) if e - s >= min_len]


def plan(ranges: list[tuple[float, float]], peak: float | None, recipe: dict, opts: dict,
         silence_fn=None) -> list[Piece]:
    """Pieces in output order. `peak` is an absolute source time (or None). Ranges are absolute source times."""
    pieces: list[Piece] = []
    for i, (a, b) in enumerate(ranges):
        L = b - a
        keep = [(0.0, L)]
        if recipe.get("dead_air") and opts.get("dead_air", True) and silence_fn and len(ranges) == 1:
            sil = silence_fn(a, b)
            removed = 0.0
            for s, e in sil:
                if peak is not None and a + s - 2 < peak < a + e + 2:
                    continue
                cs, ce = s + 0.22, e - 0.22
                if ce - cs < 0.3:
                    continue
                new = []
                for ka, kb in keep:
                    if ce <= ka or cs >= kb:
                        new.append((ka, kb))
                        continue
                    if cs > ka:
                        new.append((ka, cs))
                    if ce < kb:
                        new.append((ce, kb))
                keep = new
                removed += ce - cs
            if removed > 0.35 * L:  # mostly silent = probably game audio only; don't butcher it
                keep = [(0.0, L)]
        for ka, kb in keep:
            sm = None
            if recipe.get("slowmo") and opts.get("slowmo", True) and peak is not None and len(ranges) == 1:
                p = peak - a
                s0, s1 = p - 0.5, p + 0.7
                if ka + 1.0 < s0 and s1 < kb - 0.3:
                    sm = (s0, s1)
            if sm:
                pieces += [Piece(i, ka, sm[0]), Piece(i, sm[0], sm[1], 0.5, "slowmo"), Piece(i, sm[1], kb)]
            else:
                pieces.append(Piece(i, ka, kb))
    total = sum(p.out_len for p in pieces)
    if (recipe.get("teaser") and opts.get("teaser", True) and peak is not None and len(ranges) == 1
            and total >= 14 and peak - ranges[0][0] > 4.0):
        p = peak - ranges[0][0]
        pieces.insert(0, Piece(0, max(0.0, p - 0.9), p + 0.6, 1.0, "teaser"))
    return [pc for pc in pieces if pc.b - pc.a >= 0.12]


def build(src: Path, ranges: list[tuple[float, float]], peak: float | None, recipe: dict, opts: dict,
          out: Path, timeout: float = 900) -> Cut:
    src = Path(src)
    info = ffmpeg.probe(src)
    audio = ffmpeg.has_audio(info)
    pieces = plan(ranges, peak, recipe, opts, silence_fn=lambda a, b: silences(src, a, b))
    args: list = []
    for a, b in ranges:
        args += ["-ss", f"{a:.3f}", "-t", f"{b - a + 0.05:.3f}", "-i", src]
    g, cat = [], []
    for k, pc in enumerate(pieces):
        sp = f"/{pc.speed}" if pc.speed != 1.0 else ""
        g.append(f"[{pc.src_i}:v]trim=start={pc.a:.3f}:end={pc.b:.3f},setpts=(PTS-STARTPTS){sp},"
                 f"fps=30,scale=-2:'min(1080,ih)',setsar=1,format=yuv420p[v{k}]")
        if audio:
            tempo = f",atempo={pc.speed}" if pc.speed != 1.0 else ""
            g.append(f"[{pc.src_i}:a]atrim=start={pc.a:.3f}:end={pc.b:.3f},asetpts=PTS-STARTPTS{tempo},"
                     f"aresample=44100,aformat=channel_layouts=stereo[a{k}]")
        else:
            g.append(f"anullsrc=r=44100:cl=stereo,atrim=0:{pc.out_len:.3f}[a{k}]")
        cat.append(f"[v{k}][a{k}]")
    g.append(f"{''.join(cat)}concat=n={len(pieces)}:v=1:a=1[v][a]")
    # different source sizes (compilation from different videos) are normalised by scale above; same-source here
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(args + ["-filter_complex", ";".join(g), "-map", "[v]", "-map", "[a]", "-c:v", "libx264",
                       "-preset", "ultrafast", "-crf", "16", "-c:a", "aac", "-b:a", "192k", out], timeout=timeout)
    # timeline bookkeeping
    joins, slow, starts = [], [], []
    t = 0.0
    teaser_end = None
    peak_out = None
    prev = None
    for pc in pieces:
        if prev is not None:
            if prev.tag == "teaser":
                joins.append((round(t, 3), "teaser"))
            elif pc.src_i != prev.src_i:
                joins.append((round(t, 3), "range"))
            elif pc.tag != "slowmo" and prev.tag != "slowmo" and abs(pc.a - prev.b) > 0.05:
                joins.append((round(t, 3), "jump"))
        if pc.tag != "teaser" and (prev is None or pc.src_i != prev.src_i or prev.tag == "teaser"):
            starts.append(round(t, 3))
        if pc.tag == "teaser":
            teaser_end = round(t + pc.out_len, 3)
        if pc.tag == "slowmo":
            slow.append((round(t, 3), round(t + pc.out_len, 3)))
        if peak is not None and pc.tag != "teaser" and peak_out is None:
            p = peak - ranges[pc.src_i][0]
            if pc.a <= p <= pc.b:
                peak_out = round(t + (p - pc.a) / pc.speed, 3)
        t += pc.out_len
        prev = pc
    return Cut(path=out, dur=ffmpeg.duration(out), joins=joins, teaser_end=teaser_end, slowmo=slow, peak=peak_out,
               range_starts=starts, pieces=[pc.__dict__ for pc in pieces])
