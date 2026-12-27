"""ffmpeg / ffprobe helpers."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


class FFmpegError(RuntimeError):
    pass


def run(args: list[str], timeout: float | None = None, quiet: bool = True) -> str:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-nostdin", "-loglevel", "error" if quiet else "info", *map(str, args)]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    if p.returncode != 0:
        tail = "\n".join(p.stderr.strip().splitlines()[-20:])
        raise FFmpegError(f"ffmpeg failed ({p.returncode}):\n{tail}")
    return p.stderr


def analyze(args: list[str], timeout: float | None = None) -> str:
    """Run ffmpeg with info logging to null output and return stderr (for detect/ebur128 filters)."""
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", *map(str, args), "-f", "null", "-"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    if p.returncode != 0:
        raise FFmpegError("\n".join(p.stderr.strip().splitlines()[-20:]))
    return p.stderr


def probe(path: str | Path) -> dict:
    p = subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
                       capture_output=True, text=True)
    if p.returncode != 0:
        raise FFmpegError(p.stderr[-500:])
    return json.loads(p.stdout)


def duration(path) -> float:
    return float(probe(path)["format"].get("duration", 0) or 0)


def video_stream(info: dict) -> dict | None:
    return next((s for s in info["streams"] if s.get("codec_type") == "video"), None)


def has_audio(path_or_info) -> bool:
    info = path_or_info if isinstance(path_or_info, dict) else probe(path_or_info)
    return any(s.get("codec_type") == "audio" for s in info["streams"])


_EBU = re.compile(r"t:\s*([\d.]+)\s+.*?M:\s*(-?[\d.inf]+)")


def loudness_series(path, step: float = 0.5, start: float | None = None, dur: float | None = None
                    ) -> list[tuple[float, float]]:
    """Momentary loudness (LUFS) sampled every `step` seconds."""
    args = []
    if start is not None:
        args += ["-ss", start]
    if dur is not None:
        args += ["-t", dur]
    args += ["-i", path, "-vn", "-af", "ebur128=peak=none"]
    out = analyze(args)
    pts, last = [], -1e9
    for m in _EBU.finditer(out):
        t = float(m.group(1))
        try:
            v = float(m.group(2))
        except ValueError:
            v = -70.0
        if t - last >= step - 1e-6:
            pts.append((t + (start or 0), max(v, -70.0)))
            last = t
    return pts


def integrated_loudness(path) -> float | None:
    out = analyze(["-i", path, "-vn", "-af", "ebur128=peak=none"])
    m = re.findall(r"I:\s+(-?[\d.]+) LUFS", out)
    return float(m[-1]) if m else None


def scene_times(path, thr: float = 0.3, max_seconds: float | None = None) -> list[float]:
    args = ["-i", path]
    if max_seconds:
        args = ["-t", max_seconds] + args
    out = analyze(args + ["-an", "-vf", f"fps=4,scale=256:-2,select='gt(scene,{thr})',showinfo"])
    return [float(x) for x in re.findall(r"pts_time:([\d.]+)", out)]


def detect_problems(path) -> dict:
    """Seconds of black / frozen / silent content."""
    out = analyze(["-i", path, "-vf", "blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=2",
                   "-af", "silencedetect=n=-40dB:d=1"])
    black = sum(float(x) for x in re.findall(r"black_duration:([\d.]+)", out))
    freeze = sum(float(x) for x in re.findall(r"freeze_duration: ([\d.]+)", out))
    silence = sum(float(x) for x in re.findall(r"silence_duration: ([\d.]+)", out))
    return {"black_s": black, "freeze_s": freeze, "silence_s": silence}


def extract_frame(path, t: float, out: Path, width: int | None = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    run(["-ss", f"{t:.3f}", "-i", path, "-frames:v", "1", *vf, "-q:v", "2", out])
    return Path(out)


def extract_audio(path, out: Path, start: float | None = None, dur: float | None = None) -> Path:
    args = []
    if start is not None:
        args += ["-ss", f"{start:.3f}"]
    if dur is not None:
        args += ["-t", f"{dur:.3f}"]
    run([*args, "-i", path, "-vn", "-ac", "1", "-ar", "16000", out])
    return Path(out)


def esc_filter_path(p: Path | str) -> str:
    """Escape a path for use inside a filtergraph option value."""
    s = str(Path(p).resolve()).replace("\\", "/")
    return s.replace(":", r"\:").replace("'", r"\'").replace(",", r"\,")


_FILTERS: set[str] | None = None


def has_filter(name: str) -> bool:
    """True if this ffmpeg build has the filter (old/minimal builds lack dblur, lut3d...). Cached per process."""
    global _FILTERS
    if _FILTERS is None:
        import subprocess
        try:
            out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True,
                                 timeout=20).stdout
            _FILTERS = {ln.split()[1] for ln in out.splitlines() if len(ln.split()) > 2 and ln[:1] == " "}
        except Exception:
            _FILTERS = set()
    return not _FILTERS or name in _FILTERS  # unknown -> assume yes
