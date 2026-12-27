"""v2 tools:  .venv\\Scripts\\python -m clipfactory.v2 <command>

  sfx                       create the free sound-effect pack in assets/sfx/
  selftest                  render 3 demo reels (fight / funny / compilation) from a test pattern -> data/previews/
  try VIDEO --start 60 --end 95 --type fight --peak 80 --hook "..." [--send]
                            render one reel from any local video with the v2 editor (captions synced) -> data/previews/
  rescan VIDEO_ID           re-download a YouTube video and let v2 scout it again (e.g. 169ZzvPxvvM)
  scout [--source ID]       run the v2 scout now on one downloaded source
  stats                     v2 clips by type / status"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path


def _ctx():
    from ..cli import make_ctx
    ctx = make_ctx()
    # previews may render without captions if the speech model isn't downloaded yet (production waits instead)
    ctx.cfg.setdefault("v2", {}).setdefault("captions", {}).setdefault("require_model", False)
    return ctx


def cmd_sfx(_a) -> None:
    from ..config import ROOT
    from . import sfx
    files = sfx.ensure(ROOT / "assets" / "sfx")
    print("SFX ready:", ", ".join(sorted(files)))


def _fake(ctx, video: Path, start: float, end: float, kind: str, peak, hook: str, ranges=None, series=None,
          clip_id: int = 900000):
    feats = {"v2": True, "type": kind, "format": "compilation" if kind == "compilation" else "single",
             "ranges": ranges or [[start, end]], "peak": peak, "hook": hook, "emphasis": [], "outro_title": "",
             "series": series, "source_path": str(video)}
    clip = {"id": clip_id, "features": json.dumps(feats), "start_s": start, "end_s": end, "hook_text": hook,
            "lang": "hi"}
    source = {"local_dir": str(video.parent), "channel_name": "Creator"}
    acc = ctx.cfg["accounts"][0]
    prof = ctx.cfg["profiles"].get((acc.get("profiles") or [None])[0], {}) if ctx.cfg.get("profiles") else {}
    return clip, source, acc, prof


def _render_preview(ctx, clip, source, acc, prof, name: str, fast: bool) -> Path:
    from . import render as v2render
    t = time.time()
    res = v2render.render_one(ctx, None, clip, source, acc, prof, fast=fast)
    out = ctx.data / "previews" / f"{name}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(res["path"], out)
    v = res["variant"]
    print(f"  {out}  ({res['duration']:.1f}s, rendered in {time.time() - t:.0f}s) layout={v['layout']} "
          f"grade={v['grade']} sfx={v['sfx']} teaser={v['teaser']} slowmo={v['slowmo']} words={v['n_caption_words']}")
    return out


def cmd_selftest(a) -> None:
    from ..services import ffmpeg
    ctx = _ctx()
    d = ctx.data / "previews" / "v2_selftest_src"
    d.mkdir(parents=True, exist_ok=True)
    src = d / "source.mp4"
    if not src.exists():
        ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=1920x1080:rate=30:duration=45", "-f", "lavfi", "-i",
                    "sine=frequency=220:duration=45,volume='if(between(t,10,12)+between(t,30,31.5),0,1)':eval=frame",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", src])
    print("v2 selftest (test pattern, no AI calls):")
    outs = []
    for kind, s, e, peak, hook in (("fight", 4, 34, 22.0, "Police ne galat bande se panga le liya"),
                                   ("funny", 2, 28, 18.0, "Bhai ye kya ho gaya")):
        c, so, acc, prof = _fake(ctx, src, s, e, kind, peak, hook)
        outs.append(_render_preview(ctx, c, so, acc, prof, f"v2_selftest_{kind}", fast=True))
    c, so, acc, prof = _fake(ctx, src, 1, 40, "compilation", None, "Top 3 moments jo miss nahi karne",
                             ranges=[[1, 7], [14, 20], [33, 40]])
    outs.append(_render_preview(ctx, c, so, acc, prof, "v2_selftest_compilation", fast=True))
    print("OK - open the files above to see the edits.")


def cmd_try(a) -> None:
    ctx = _ctx()
    video = Path(a.video).resolve()
    series = {"id": "try", "arc": "try", "part": a.part, "of": a.part + 1} if a.part else None
    c, so, acc, prof = _fake(ctx, video, a.start, a.end, a.type, a.peak, a.hook, series=series)
    out = _render_preview(ctx, c, so, acc, prof, f"v2_try_{a.type}_{int(a.start)}", fast=a.fast)
    if a.send:
        from ..services import telegram
        telegram.send_video(out, caption=f"v2 try: {a.type} {a.start}-{a.end}s")


def cmd_rescan(a) -> None:
    ctx = _ctx()
    r = ctx.db.execute("SELECT id, status, local_dir FROM sources WHERE video_id=?", (a.video_id,)).fetchone()
    if not r:
        print("source not found; add it first:  clipfactory add-url <link>")
        return
    ctx.db.execute("UPDATE sources SET status='approved', error=NULL WHERE id=?", (r["id"],))
    ctx.db.commit()
    print(f"source {a.video_id}: {r['status']} -> approved (download + v2 scout on the next tick)")


def cmd_scout(a) -> None:
    from . import scout
    from .gemini import Gemini
    ctx = _ctx()
    gem = Gemini(ctx)
    if not gem.available():
        print("Gemini not available (GEMINI_API_KEY / google-genai)")
        return
    q = "SELECT * FROM sources WHERE id=?" if a.source else \
        "SELECT * FROM sources WHERE status='downloaded' ORDER BY priority DESC LIMIT 1"
    row = ctx.db.execute(q, (a.source,) if a.source else ()).fetchone()
    if not row or not row["local_dir"] or not (Path(row["local_dir"]) / "source.mp4").exists():
        print("no downloaded source with a video file")
        return
    print("clips created:", scout.scout_source(ctx, gem, row))


def cmd_stats(_a) -> None:
    ctx = _ctx()
    rows = ctx.db.execute("SELECT c.features, c.status FROM clips c WHERE c.features LIKE '%\"v2\": true%'").fetchall()
    agg: dict[tuple, int] = {}
    for r in rows:
        f = json.loads(r["features"])
        k = ("compilation" if f.get("format") == "compilation" else f.get("type"), r["status"])
        agg[k] = agg.get(k, 0) + 1
    for (t, s), n in sorted(agg.items()):
        print(f"{t:12s} {s:10s} {n}")
    print("total v2 clips:", len(rows))


def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog="python -m clipfactory.v2", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sfx").set_defaults(fn=cmd_sfx)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    t = sub.add_parser("try")
    t.add_argument("video")
    t.add_argument("--start", type=float, required=True)
    t.add_argument("--end", type=float, required=True)
    t.add_argument("--type", default="fight")
    t.add_argument("--peak", type=float, default=None)
    t.add_argument("--hook", default="Ye moment dekh ke hosh ud jayenge")
    t.add_argument("--part", type=int, default=0)
    t.add_argument("--fast", action="store_true")
    t.add_argument("--send", action="store_true", help="also send to your Telegram")
    t.set_defaults(fn=cmd_try)
    r = sub.add_parser("rescan")
    r.add_argument("video_id")
    r.set_defaults(fn=cmd_rescan)
    s = sub.add_parser("scout")
    s.add_argument("--source", type=int, default=None)
    s.set_defaults(fn=cmd_scout)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main(sys.argv[1:])
