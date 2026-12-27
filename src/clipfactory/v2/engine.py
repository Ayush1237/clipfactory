"""v2 single-pass render: layout + grade + shake/flash/glitch + captions + progress bar
+ original audio + synthesized SFX + (optional) ducked music bed. Instagram-safe encode."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..render.layouts import video_graph
from ..services import ffmpeg
from . import fx


@dataclass
class Job:
    src: Path                       # the cut file (timeline == final reel)
    out: Path
    layout: str = "full_middle"
    zoom: float = 1.0
    facebox: dict | None = None
    pan: list = field(default_factory=list)
    punches: list = field(default_factory=list)
    ass: Path | None = None
    fontsdir: Path | None = None
    grade: str | None = "clean"
    shake_times: list = field(default_factory=list)
    flash_times: list = field(default_factory=list)
    glitch_times: list = field(default_factory=list)
    slowmo: list = field(default_factory=list)
    outro_dim: float | None = None
    sfx: list = field(default_factory=list)       # [(path, t_seconds)]
    sfx_db: float = -5.0
    music: Path | None = None
    music_volume: float = 0.10
    accent: str = "0xFFD400"
    end_card: Path | None = None    # designed cover shown at the very end -> Instagram uses it as the reel cover
    end_card_secs: float = 0.6
    lut: Path | None = None         # per-clip Lumetri-style grade (.cube); replaces `grade` when set
    finish: dict = field(default_factory=dict)   # bloom / grain / vignette / sharpen
    whip_times: list = field(default_factory=list)
    chroma_times: list = field(default_factory=list)
    voice_clarity: bool = True      # EQ presence + gentle compression so the streamer's voice cuts through
    bleeps: list = field(default_factory=list)   # [(start, end)] spoken strong words -> beep
    sfx_seed: int = 0               # small per-reel pitch variation so SFX never sound copy-pasted
    intro_voice: Path | None = None  # your recorded line, played at the start with the game audio ducked
    preset: str = "veryfast"
    crf: int = 20


def build_args(job: Job) -> list:
    info = ffmpeg.probe(job.src)
    vs = ffmpeg.video_stream(info)
    sw, sh = int(vs["width"]), int(vs["height"])
    d = float(info["format"].get("duration") or 0)
    args: list = ["-i", job.src]
    nxt = 1
    sfx_in = []
    for p, t in job.sfx:
        args += ["-i", p]
        sfx_in.append((nxt, t))
        nxt += 1
    ec = None
    if job.end_card and Path(job.end_card).exists():
        args += ["-loop", "1", "-framerate", "30", "-t", f"{job.end_card_secs + 0.5:.2f}", "-i", job.end_card]
        ec = nxt
        nxt += 1
    mi = None
    if job.music:
        args += ["-stream_loop", "-1", "-i", job.music]
        mi = nxt
        nxt += 1

    chain = ["fps=30", "setsar=1"]
    fin = job.finish or {}
    if job.lut and Path(job.lut).exists() and ffmpeg.has_filter("lut3d"):
        chain += fx.lut(job.lut)
        chain += fx.sharpen(float(fin.get("sharpen", 0.45)))
        chain += fx.vignette(fin.get("vignette"))
    elif job.grade:
        chain.append(fx.grade(job.grade))
    chain += fx.slowmo_tint(job.slowmo)
    if job.shake_times:
        chain.append(fx.shake(job.shake_times))
    chain += fx.whip(job.whip_times) if ffmpeg.has_filter("dblur") else []
    chain += fx.chroma_hit(job.chroma_times)
    chain += fx.flashes(job.flash_times)
    chain += fx.glitch(job.glitch_times)
    chain += fx.grain(int(fin.get("grain", 0)))
    if job.outro_dim is not None:
        chain.append(f"eq=saturation=0.45:brightness=-0.12:enable='gte(t,{job.outro_dim:.2f})'")
    g = [video_graph(job.layout, sw, sh, job.zoom, job.facebox, job.punches, job.pan), f"[v0]{','.join(chain)}[v1]"]
    last = "v1"
    if float(fin.get("bloom", 0)) > 0 and ffmpeg.has_filter("colorlevels") and ffmpeg.has_filter("blend"):
        g.append(fx.bloom_graph(last, "vbl", float(fin["bloom"])))
        last = "vbl"
    if job.ass:
        fd = f":fontsdir='{ffmpeg.esc_filter_path(job.fontsdir)}'" if job.fontsdir and Path(job.fontsdir).exists() else ""
        g.append(f"[{last}]ass=filename='{ffmpeg.esc_filter_path(job.ass)}'{fd}[v2]")
        last = "v2"
    g.append(f"color=c={job.accent}:s=1080x10:r=30[bar];[{last}][bar]overlay=x='-w+w*t/{d:.3f}':y=1910:shortest=1[v3]")
    total = d
    if ec is not None:  # hold the last frame and lay the designed cover over it for the final moment
        es = job.end_card_secs
        total = d + es
        g.append(f"[{ec}:v]scale=1080:1920,fps=30,setsar=1,format=yuv420p,trim=duration={es:.3f},"
                 f"setpts=PTS-STARTPTS[ecv];[v3]format=yuv420p,setsar=1[v3f];[v3f][ecv]concat=n=2:v=1:a=0[v3c]")
        g.append("[v3c]format=yuv420p[vout]")
    else:
        g.append("[v3]format=yuv420p[vout]")  # hard start on the action, hard end = smooth loop

    gain = 0.0
    if ffmpeg.has_audio(info):
        voice = (",highpass=f=70,equalizer=f=2800:t=q:w=1.1:g=2.5,"
                 "acompressor=threshold=0.1:ratio=2.5:attack=8:release=200:makeup=1") if job.voice_clarity else ""
        g.append(f"[0:a]aresample=44100,aformat=channel_layouts=stereo{voice}[a0]")
        try:
            out = ffmpeg.analyze(["-i", job.src, "-vn", "-af", "ebur128=peak=none"])
            m = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
            if m and float(m[-1]) > -70:
                gain = max(-20.0, min(24.0, -14.0 - float(m[-1]) + (1.0 if job.voice_clarity else 0.0)))
        except ffmpeg.FFmpegError:
            pass
    else:
        g.append(f"anullsrc=r=44100:cl=stereo,atrim=0:{d:.3f}[a0]")
    a = "a0"
    if job.intro_voice and Path(job.intro_voice).exists():
        vi = len([x for x in args if x == "-i"])
        args += ["-i", str(job.intro_voice)]
        vd = min(4.0, ffmpeg.duration(Path(job.intro_voice)))
        g.append(f"[{a}]volume=0.28:enable='between(t,0.15,{0.15 + vd:.2f})'[a0d];"
                 f"[{vi}:a]aresample=44100,aformat=channel_layouts=stereo,adelay=150|150,volume=1.5,"
                 f"apad=whole_dur={d:.3f}[vox];[a0d][vox]amix=inputs=2:duration=first:normalize=0[a0v]")
        a = "a0v"
    if job.bleeps:  # mute the word and lay a TV-style beep over it
        en = "+".join(f"between(t,{s:.2f},{e:.2f})" for s, e in job.bleeps)
        g.append(f"[a0]volume=0:enable='{en}'[a0q];"
                 f"sine=frequency=1000:sample_rate=44100:duration={d:.3f},aformat=channel_layouts=stereo,"
                 f"volume=0.16,volume=0:enable='not({en})'[beep];"
                 f"[a0q][beep]amix=inputs=2:duration=first:normalize=0[a0b]")
        a = "a0b"
    if mi is not None:  # music bed ducks under the voice/game audio (sidechain)
        g.append(f"[{a}]asplit=2[a0m][a0sc];[{mi}:a]aresample=44100,aformat=channel_layouts=stereo,"
                 f"volume={job.music_volume:.3f}[mu];"
                 f"[mu][a0sc]sidechaincompress=threshold=0.03:ratio=10:attack=15:release=350[duck];"
                 f"[a0m][duck]amix=inputs=2:duration=first:normalize=0[am]")
        a = "am"
    if sfx_in:
        parts = []
        import random as _r
        rnd = _r.Random(job.sfx_seed)
        for k, (idx, t) in enumerate(sfx_in):
            ms = int(max(0.0, t) * 1000)
            pitch = f"asetrate=44100*{rnd.uniform(0.93, 1.07):.3f},aresample=44100," if job.sfx_seed else ""
            g.append(f"[{idx}:a]aresample=44100,{pitch}aformat=channel_layouts=stereo,"
                     f"volume={job.sfx_db - gain:.1f}dB,adelay={ms}|{ms}[s{k}]")
            parts.append(f"[s{k}]")
        g.append(f"[{a}]{''.join(parts)}amix=inputs={len(parts) + 1}:duration=first:normalize=0[asfx]")
        a = "asfx"
    pad = f",apad=pad_dur={total - d:.3f}" if total > d else ""
    g.append(f"[{a}]volume={gain:.2f}dB,alimiter=limit=0.84:level=disabled,"
             f"afade=t=in:d=0.02,afade=t=out:st={max(0, d - 0.12):.3f}:d=0.12{pad},aresample=44100[aout]")
    return args + ["-filter_complex", ";".join(g), "-map", "[vout]", "-map", "[aout]", "-t", f"{total:.3f}",
                   "-c:v", "libx264", "-preset", job.preset, "-crf", str(job.crf), "-profile:v", "high",
                   "-level:v", "4.1", "-pix_fmt", "yuv420p", "-r", "30", "-maxrate", "8M", "-bufsize", "16M",
                   "-g", "60", "-movflags", "+faststart",
                   "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", job.out]


def render(job: Job, timeout: float = 1800) -> Path:
    Path(job.out).parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(build_args(job), timeout=timeout)
    return Path(job.out)
