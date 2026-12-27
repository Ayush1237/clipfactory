"""Pre-upload checks and an Instagram-safe re-encode (fixes 'ProcessingFailedError' style rejections)."""
from __future__ import annotations

from pathlib import Path

from .services import ffmpeg

IG_SAFE_ARGS = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-profile:v", "high", "-level:v", "4.1",
                "-pix_fmt", "yuv420p", "-r", "30", "-g", "60", "-maxrate", "8M", "-bufsize", "16M",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart"]


def ig_problems(path: Path) -> list[str]:
    """Things Instagram's processing commonly rejects. Empty list = looks safe."""
    p = Path(path)
    if not p.exists():
        return ["file missing"]
    try:
        info = ffmpeg.probe(p)
    except ffmpeg.FFmpegError as e:
        return [f"unreadable: {str(e)[:80]}"]
    out = []
    v = ffmpeg.video_stream(info)
    a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    dur = float(info["format"].get("duration") or 0)
    if not v:
        return ["no video stream"]
    if v.get("codec_name") != "h264":
        out.append(f"video codec {v.get('codec_name')}")
    if v.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
        out.append(f"pixel format {v.get('pix_fmt')}")
    w, h = int(v.get("width") or 0), int(v.get("height") or 0)
    if not (w and h) or abs(w / h - 9 / 16) > 0.02 or w > 1920 or h > 1920 * 16 / 9:
        out.append(f"size {w}x{h}")
    try:
        num, den = (v.get("avg_frame_rate") or "30/1").split("/")
        fps = float(num) / float(den or 1)
        if not 23 <= fps <= 60.5:
            out.append(f"fps {fps:.1f}")
    except (ValueError, ZeroDivisionError):
        out.append("fps unknown")
    br = int(info["format"].get("bit_rate") or 0)
    if br > 20_000_000:
        out.append(f"bitrate {br // 1_000_000} Mbps")
    if not a:
        out.append("no audio")
    elif a.get("codec_name") != "aac":
        out.append(f"audio codec {a.get('codec_name')}")
    if not 3 <= dur <= 180:
        out.append(f"duration {dur:.1f}s")
    if p.stat().st_size > 250 * 1024 * 1024:
        out.append("file > 250 MB")
    return out


def ig_safe_transcode(path: Path) -> Path:
    """Re-encode to Instagram's safest spec (1080x1920, H.264 High@4.1, 30 fps, AAC stereo). Replaces the file."""
    p = Path(path)
    tmp = p.with_name(p.stem + "_igsafe.mp4")
    vf = "scale=1080:1920:force_original_aspect_ratio=decrease,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,setsar=1"
    info = ffmpeg.probe(p)
    has_a = ffmpeg.has_audio(info)
    args = ["-i", p]
    if not has_a:
        args += ["-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo"]
    args += ["-vf", vf, "-map", "0:v:0", "-map", "0:a:0" if has_a else "1:a:0", "-shortest", *IG_SAFE_ARGS, tmp]
    ffmpeg.run(args, timeout=1800)
    tmp.replace(p)
    return p
