"""Single-pass ffmpeg render: layout + captions + progress bar + fades + voice/music mix + loudnorm."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from ..services import ffmpeg
from .layouts import video_graph


@dataclass
class RenderJob:
    src: Path
    start: float
    dur: float
    out: Path
    layout: str = "blur_fill"
    zoom: float = 1.0
    facebox: dict | None = None
    ass: Path | None = None
    fontsdir: Path | None = None
    voice: Path | None = None
    voice_dur: float = 0.0
    music: Path | None = None
    accent: str = "0xFFD400"
    progress_bar: bool = True
    preset: str = "veryfast"
    crf: int = 20
    punches: list = field(default_factory=list)   # times (s) for punch-in zooms on reactions
    flashes: list = field(default_factory=list)   # times (s) for a quick white flash
    grade: bool = False                           # punchy contrast/saturation + sharpen
    outro_dim: float | None = None                # time (s) to desaturate/dim for the outro title
    pan: list = field(default_factory=list)       # focus_pan keyframes [(t, centre_x 0..1)]
    extra: dict = field(default_factory=dict)


def build_args(job: RenderJob) -> list:
    info = ffmpeg.probe(job.src)
    vs = ffmpeg.video_stream(info)
    sw, sh = int(vs["width"]), int(vs["height"])
    d = job.dur
    args: list = ["-ss", f"{job.start:.3f}", "-t", f"{d:.3f}", "-i", job.src]
    idx = 1
    vi = mi = None
    if job.voice:
        args += ["-i", job.voice]
        vi, idx = idx, idx + 1
    if job.music:
        args += ["-stream_loop", "-1", "-i", job.music]
        mi, idx = idx, idx + 1

    fx = ["fps=30", "setsar=1"]
    if job.grade:
        fx.append("eq=contrast=1.08:saturation=1.25,unsharp=5:5:0.5")
    for t in job.flashes:
        fx.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=white@0.55:t=fill:enable='between(t,{t:.2f},{t + 0.07:.2f})'")
    if job.outro_dim is not None:
        fx.append(f"eq=saturation=0.45:brightness=-0.12:enable='gte(t,{job.outro_dim:.2f})'")
    g = [video_graph(job.layout, sw, sh, job.zoom, job.facebox, job.punches, job.pan), f"[v0]{','.join(fx)}[v1]"]
    last = "v1"
    if job.ass:
        fd = f":fontsdir='{ffmpeg.esc_filter_path(job.fontsdir)}'" if job.fontsdir and Path(job.fontsdir).exists() else ""
        g.append(f"[{last}]ass=filename='{ffmpeg.esc_filter_path(job.ass)}'{fd}[v2]")
        last = "v2"
    if job.progress_bar:
        g.append(f"color=c={job.accent}:s=1080x10:r=30[bar];[{last}][bar]overlay=x='-w+w*t/{d:.3f}':y=1910:shortest=1[v3]")
        last = "v3"
    g.append(f"[{last}]fade=t=in:st=0:d=0.15,fade=t=out:st={max(0, d - 0.3):.3f}:d=0.3,format=yuv420p[vout]")

    gain = 0.0
    if ffmpeg.has_audio(info):
        g.append("[0:a]aresample=44100,aformat=channel_layouts=stereo[a0]")
        try:  # measured gain is far more reliable than single-pass loudnorm on dynamic audio
            series = ffmpeg.analyze(["-ss", f"{job.start:.3f}", "-t", f"{d:.3f}", "-i", job.src, "-vn",
                                     "-af", "ebur128=peak=none"])
            import re
            m = re.findall(r"I:\s+(-?[\d.]+) LUFS", series)
            if m and float(m[-1]) > -70:
                gain = max(-20.0, min(24.0, -14.0 - float(m[-1])))
        except ffmpeg.FFmpegError:
            pass
    else:
        g.append(f"anullsrc=r=44100:cl=stereo,atrim=0:{d:.3f}[a0]")
    a = "a0"
    if vi is not None:
        vd = job.voice_dur + 0.3
        g.append(f"[a0]volume='if(lt(t,{vd:.2f}),0.25,1)':eval=frame[a0d];"
                 f"[{vi}:a]adelay=150|150,aresample=44100,aformat=channel_layouts=stereo,volume=1.5[vo];"
                 f"[a0d][vo]amix=inputs=2:duration=first:normalize=0[a1]")
        a = "a1"
    if mi is not None:
        g.append(f"[{mi}:a]volume=0.06,aresample=44100,aformat=channel_layouts=stereo[mu];"
                 f"[{a}][mu]amix=inputs=2:duration=first:normalize=0[a2]")
        a = "a2"
    g.append(f"[{a}]volume={gain:.2f}dB,alimiter=limit=0.84:level=disabled,"
             f"afade=t=in:d=0.1,afade=t=out:st={max(0, d - 0.3):.3f}:d=0.3,aresample=44100[aout]")

    return args + ["-filter_complex", ";".join(g), "-map", "[vout]", "-map", "[aout]", "-t", f"{d:.3f}",
                   "-c:v", "libx264", "-preset", job.preset, "-crf", str(job.crf), "-profile:v", "high",
                   "-level:v", "4.1", "-pix_fmt", "yuv420p", "-r", "30", "-g", "60", "-maxrate", "8M",
                   "-bufsize", "16M", "-movflags", "+faststart",
                   "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", job.out]  # Instagram-safe


def render(job: RenderJob, timeout: float = 1800) -> Path:
    Path(job.out).parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(build_args(job), timeout=timeout)
    return Path(job.out)
