"""Generate small test fixtures (P00). Usage: python scripts/make_fixture.py"""
import shutil
import subprocess
from pathlib import Path

FIX = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
FIX.mkdir(parents=True, exist_ok=True)

# tone with two loud bursts at 3s and 7s
AUDIO = (
    "sine=f=440:d=10,volume='if(between(t,3,3.6)+between(t,7,7.6),1.0,0.15)':eval=frame"
)


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


def main() -> None:
    ff("-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=10",
       "-f", "lavfi", "-i", AUDIO,
       "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
       str(FIX / "sample_16x9.mp4"))
    ff("-i", str(FIX / "sample_16x9.mp4"),
       "-vf", "drawbox=x=1480:y=740:w=400:h=300:color=white@1:t=fill",
       "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "copy",
       str(FIX / "sample_facecam.mp4"))
    if shutil.which("edge-tts"):
        subprocess.run(["edge-tts", "--voice", "hi-IN-MadhurNeural", "--text",
                        "भाई यह जीटीए छह का सबसे बड़ा सीक्रेट है", "--write-media", str(FIX / "speech_hi.mp3")], check=False)
        subprocess.run(["edge-tts", "--voice", "en-IN-PrabhatNeural", "--text",
                        "This is the craziest detail in the new GTA six trailer", "--write-media", str(FIX / "speech_en.mp3")], check=False)
    print("fixtures ready in", FIX)


if __name__ == "__main__":
    main()
