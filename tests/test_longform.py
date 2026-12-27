"""v3.4 long videos: plan from clues, Gemini watches on YouTube, only final clips are downloaded, resumable."""
import json

from clipfactory import db
from clipfactory.services import ffmpeg
from clipfactory.v2 import longform

from conftest import add_source


def test_windows_merge_split_and_rank():
    parts = [{"start": 100, "end": 400, "why": "chat", "type": "fight", "priority": 6},
             {"start": 380, "end": 700, "why": "comments", "type": "fight", "priority": 8},
             {"start": 5000, "end": 5030, "why": "x", "type": "funny", "priority": 9},
             {"start": 20000, "end": 23000, "why": "mission", "type": "mission", "priority": 7}]
    w = longform.windows(parts, 86400, 600, 40)
    assert w[0]["priority"] >= 9 and w[0]["end"] - w[0]["start"] >= 90       # short part widened
    merged = [x for x in w if x["start"] <= 150]
    assert merged and merged[0]["priority"] > 8 and "comments" in merged[0]["why"]  # clues agree -> boosted
    assert sum(1 for x in w if x["start"] >= 20000) >= 3                     # 50 min part split into ~10 min


def test_comment_timestamps_and_relative_times():
    info = {"comments": [{"text": "3:14:20 bhai ye scene 😂", "like_count": 50},
                         {"text": "12:05 mission fail lol", "like_count": 5}, {"text": "no time here"}]}
    got = longform.comment_times(info, 86400)
    assert got[0][0] == 3 * 3600 + 14 * 60 + 20 and got[1][0] == 12 * 60 + 5
    assert longform._abs(7300, 7200, 7800) == 7300      # absolute answer
    assert longform._abs(100, 7200, 7800) == 7300       # relative answer
    assert longform._abs(9999, 7200, 7800) is None
    assert "[00:01]" in longform.per_minute([(65, "hello"), (70, "bhai")])


class FakeGem:
    def __init__(self, ctx):
        self.calls, self.last_error, self.quota_after = [], "", 99

    def available(self, service=None):
        return True

    def youtube_seconds_left(self, h=7.5):
        return 99999

    def generate(self, contents, service, temperature=0.2):
        return {"parts": [{"start": "01:00:00", "end": "01:10:00", "type": "fight", "why": "chase", "priority": 9},
                          {"start": "10:00:00", "end": "10:08:00", "type": "funny", "why": "bug", "priority": 8}],
                "dead": [{"start": "05:00:00", "end": "06:00:00"}]}

    def youtube_json(self, url, a, b, prompt, service="gemini_watch"):
        self.calls.append((a, b))
        if len(self.calls) > self.quota_after:
            self.last_error = "all free models for gemini_watch used up today"
            return None
        return {"moments": [{"start": longform.HMS(a + 60), "end": longform.HMS(a + 95), "peak": longform.HMS(a + 80),
                             "type": "fight", "hook": "Police ne panga liya", "hook_score": 8, "flow": 8,
                             "value": 9, "trend": 7, "standalone": True, "song": False, "unsafe": False}]}

    def video_json(self, *a, **k):
        return None


def _fake_section(url, a, b, out, fmt=None):
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg.run(["-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=10:duration={b - a:.1f}", "-f", "lavfi", "-i",
                f"sine=duration={b - a:.1f}", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-shortest", out])
    return out


def test_process_watches_resumes_and_downloads_only_clips(ctx, monkeypatch):
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda m, *a, **k: sent.append(m))
    gem = FakeGem(ctx)
    gem.quota_after = 1                                   # day 1: quota runs out after one window
    monkeypatch.setattr(longform, "Gemini", lambda c: gem)
    monkeypatch.setattr(longform, "scan", lambda c, r, i, d, L: {
        "duration": 86400, "heatmap": [], "chapters": [], "subs": [(3600, "chase start")], "chat_peaks": [],
        "comments": [], "sheets": []})
    monkeypatch.setattr(longform, "_section", _fake_section)
    batches = []
    monkeypatch.setattr(longform, "judge_many", lambda c, g, jobs: batches.append(len(jobs)) or [{
        **j["m"], "final_score": 8.4, "judged": True, "caption": "Jason vs police 😂 kaun jeeta?", "tags": ["gta6"]}
        for j in jobs])
    sid = add_source(ctx, vid="LongVideo24", status="approved")
    row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    info = {"duration": 86400, "title": "24 hour GTA 6 stream", "channel": "Techno Gamerz"}
    assert longform.process(ctx, row, info) == 1          # v4.0: the part already watched gives its reel now
    st = json.loads((ctx.data / "sources" / "LongVideo24" / "longform.json").read_text())
    assert len(st["done"]) == 1 and ctx.db.execute("SELECT status FROM sources WHERE id=?", (sid,)).fetchone()[0] == "scanning"
    assert st["n_clips"] == 1 and len(st["fin"]) == 1
    assert any("paused at 1/" in m and "1:30 pm" in m for m in sent) and any("being edited now" in m for m in sent)
    # day 2: quota back -> finishes, downloads only ~40 s per moment, creates reels on small child sources
    gem.quota_after = 99
    row = ctx.db.execute("SELECT * FROM sources WHERE id=?", (sid,)).fetchone()
    n = longform.process(ctx, row, info)
    assert n >= 1                                         # only the new moments (day 1's reel isn't made twice)
    assert ctx.db.execute("SELECT status FROM sources WHERE id=?", (sid,)).fetchone()[0] == "mined"
    kids = ctx.db.execute("SELECT * FROM sources WHERE video_id LIKE 'LongVideo24_%'").fetchall()
    assert len(kids) == len({k["video_id"] for k in kids}) >= 2
    n_clips = ctx.db.execute("SELECT COUNT(*) FROM clips c JOIN sources s ON s.id=c.source_id "
                             "WHERE s.video_id LIKE 'LongVideo24_%'").fetchone()[0]
    assert n_clips == len(kids) and any("good enough for reels" in m and f"{n_clips} good" in m for m in sent)
    assert kids and all(k["duration_s"] < 60 for k in kids) and all(k["status"] == "mined" for k in kids)
    clip = ctx.db.execute("SELECT c.* FROM clips c JOIN sources s ON s.id=c.source_id WHERE s.video_id LIKE "
                          "'LongVideo24_%'").fetchone()
    f = json.loads(clip["features"])
    assert f["v2"] and f["ig_caption"].startswith("Jason") and 0 <= clip["start_s"] < clip["end_s"] <= 60
    assert len(gem.calls) >= 2
    assert any("Downloaded only" in m for m in sent)


def test_unchecked_long_video_is_never_downloaded_whole(ctx, monkeypatch):
    from clipfactory.stages import download
    sid = add_source(ctx, vid="NotChecked1", status="approved")
    called = []
    monkeypatch.setattr(download, "_ytdlp", lambda *a: called.append(a) or {})
    download.run(ctx)
    assert not called
    db.kv_set(ctx.db, f"longscan_short:{sid}", "1")
    monkeypatch.setattr(download, "_ytdlp", lambda c, url, out: called.append(url) or
                        ((out / "source.mp4").write_bytes(b"x"), {"title": "t", "duration": 60})[1])
    download.run(ctx)
    assert called


def test_watch_channel_queues_only_new_videos(ctx, monkeypatch):
    from clipfactory.stages import channels
    sent = []
    monkeypatch.setattr("clipfactory.services.telegram.send", lambda m, *a, **k: sent.append(m))
    monkeypatch.setattr(channels, "resolve", lambda link: {"id": "UCtechno0000000000000000", "name": "Techno Gamerz"})
    seq = [[{"id": "OldStream01", "title": "old", "live": False, "upcoming": False, "tab": "streams"}],
           [{"id": "NewStream01", "title": "GTA 6 day 3", "live": False, "upcoming": False, "tab": "streams"},
            {"id": "LiveNow0001", "title": "LIVE", "live": True, "upcoming": False, "tab": "streams"},
            {"id": "OldStream01", "title": "old", "live": False, "upcoming": False, "tab": "streams"}]]
    monkeypatch.setattr(channels, "recent", lambda cid, n=6: seq.pop(0) if len(seq) > 1 else seq[0])
    ch, vids = channels.add(ctx, "https://youtube.com/@TechnoGamerzOfficial", "permission", "gta6")
    assert ch["name"] == "Techno Gamerz" and channels.listed(ctx)[0]["seen"] == ["OldStream01"]
    assert channels.run(ctx) == 1
    ids = [r[0] for r in ctx.db.execute("SELECT video_id FROM sources")]
    assert ids == ["NewStream01"] and any("New on Techno Gamerz" in m for m in sent)
    assert channels.run(ctx) == 0  # checked recently
    assert "Stopped watching" in channels.remove(ctx, "UCtechno0000000000000000") and not channels.listed(ctx)


class _Rec:
    def __init__(self, d, segs, quality="720p"):
        self.dir, self._segs, self.quality = d, segs, quality
        self.vid, self.title, self.channel = "LiveVid0001", "GTA 6 LIVE", "Techno Gamerz"
        self.ai_until, self.clipped, self.pending, self.saved = 0.0, [], [], []

    def segments(self):
        return self._segs

    def alive(self):
        return True


def test_live_ai_tick_finds_moments_per_piece(ctx, monkeypatch, tmp_path):
    from clipfactory.stages import live
    from clipfactory.v2 import gemini as gmod
    segs, t = [], 0.0
    for i in range(3):
        p = tmp_path / f"seg_{i}.ts"
        ffmpeg.run(["-f", "lavfi", "-i", "testsrc2=size=320x180:rate=10:duration=10", "-f", "lavfi", "-i",
                    "sine=duration=10", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-shortest", "-f", "mpegts", p])
        segs.append((p, t, t + 10))
        t += 10

    class G:
        def __init__(self, c):
            self.last_error = ""

        def video_json(self, px, prompt, service, **k):
            assert service == "gemini_live" and "LIVE stream" in prompt
            return {"moments": [{"start": "00:05", "end": "00:17", "peak": "00:12", "type": "fight", "hook_score": 8,
                                 "flow": 8, "value": 8, "trend": 7, "standalone": True, "hook": "Live chase"}],
                    "arcs": [{"arc": "bank_heist"}]}
    monkeypatch.setattr(gmod, "Gemini", G)
    rec = _Rec(tmp_path, segs)
    n = live.ai_tick(ctx, rec, {"piece_minutes": 0.4, "min_score": 6.5})
    assert n == 1 and rec.ai_until == 24.0 and rec.pending[0]["m"]["type"] == "fight"
    assert 4 <= rec.pending[0]["start"] <= 6 and rec.arcs == ["bank_heist"]
    saver = _Rec(tmp_path, segs, "saver")
    live.ai_tick(ctx, saver, {"piece_minutes": 0.4, "min_score": 6.5})
    assert saver.saved and not saver.pending
