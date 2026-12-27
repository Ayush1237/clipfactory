"""Gemini calls for v2: watch a video file (File API or inline) and answer in JSON; plain JSON text calls.
Model fallback chain + per-service daily caps (budget table) + timeouts. Returns None when unavailable."""
from __future__ import annotations

import os
import re
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import db
from ..services.llm import _extract_json
from . import cfg as v2cfg

DEFAULT_FALLBACKS = ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"]
_BUSY = ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "overloaded", "deadline", "timed out", "500", "INTERNAL")
_LAST_CALL: dict[str, float] = {}


def _pt_day() -> str:
    """Free-tier daily quotas reset at midnight Pacific time."""
    return datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()


class Gemini:
    def __init__(self, ctx):
        self.ctx = ctx
        self.key = os.environ.get("GEMINI_API_KEY", "")
        lc = ctx.cfg.get("llm", {})
        chain = [lc.get("model_fast")]
        for k in ("fallback_models", "fallbacks", "model_fallbacks", "models"):
            if isinstance(lc.get(k), list):
                chain += lc[k]
        chain += DEFAULT_FALLBACKS
        self.models = [m for i, m in enumerate(chain) if m and m not in chain[:i]]
        V = v2cfg(ctx)
        self.caps = V["budgets"]
        self.routes = V.get("models") or {}
        self.free = bool(V.get("free_tier", True))
        self.gaps = V.get("min_gap_s") or {"flash": 13, "lite": 5}
        self._c = None
        self.last_error = ""

    def available(self, service: str | None = None) -> bool:
        if not self.key:
            return False
        if service and all(self.exhausted(m) for m in self.chain(service)):
            return False
        try:
            import google.genai  # noqa: F401
            return True
        except ImportError:
            return False

    def _client(self):
        if self._c is None:
            from google import genai
            from google.genai import types
            self._c = genai.Client(api_key=self.key, http_options=types.HttpOptions(timeout=300_000))
        return self._c

    def chain(self, service: str) -> list[str]:
        route = [m for m in (self.routes.get(service) or []) if m]
        out = route or self.models
        return [m for i, m in enumerate(out) if m not in out[:i]]

    def exhausted(self, model: str) -> bool:
        return db.kv_get(self.ctx.db, f"gemini_exhausted:{model}") == _pt_day()

    def _throttle(self, model: str) -> None:
        if not self.free:
            return
        gap = float(self.gaps.get("lite" if "lite" in model else "flash", 13))
        wait = _LAST_CALL.get(model, 0.0) + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _LAST_CALL[model] = time.time()

    def _generate(self, contents, service: str, temperature: float, low_res: bool):
        from google.genai import types
        if not db.spend(self.ctx.db, service, 1, int(self.caps.get(service, 100))):
            self.last_error = f"ClipFactory's daily cap for {service} used up (reset ~1:30 pm IST)"
            self.ctx.log.warning("v2: daily cap for %s reached", service)
            return None
        conf = {"response_mime_type": "application/json", "temperature": temperature}
        if low_res:
            conf["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
        models = [m for m in self.chain(service) if not self.exhausted(m)]
        if not models:
            self.last_error = f"all free models for {service} used up today (reset ~1:30 pm IST)"
            self.ctx.log.info("v2: %s", self.last_error)
            return None
        for model in models:
            for attempt in range(3):
                self._throttle(model)
                try:
                    resp = self._client().models.generate_content(model=model, contents=contents,
                                                                  config=types.GenerateContentConfig(**conf))
                except Exception as e:
                    msg = str(e)
                    self.last_error = f"{model}: {msg[:300]}"
                    self.ctx.log.warning("v2 gemini %s failed (%s): %s", model, service, msg[:200])
                    low = msg.lower()
                    if "youtube" in low and ("429" in msg or "resource_exhausted" in low or "quota" in low):
                        # Google's 8 h/day of YouTube video is used up: that's not this model's limit. Remember it
                        # and stop trying other models (same answer); callers watch a small download instead.
                        db.kv_set(self.ctx.db, f"ytwatch:{_pt_day()}", str(10 * 3600))
                        self.last_error = "youtube watching limit reached for today"
                        return None
                    if "PerDay" in msg or "per day" in msg.lower():   # free daily quota used up
                        db.kv_set(self.ctx.db, f"gemini_exhausted:{model}", _pt_day())
                        break
                    if any(b in msg for b in _BUSY) and attempt < 2:  # per-minute limit / overloaded: wait
                        m = re.search(r"retry(?:Delay)?\W+(\d+(?:\.\d+)?)s", msg, re.I)
                        time.sleep(min(65.0, float(m.group(1)) + 1 if m else 20.0))
                        continue
                    break  # unknown model / still failing -> next model
                else:
                    try:
                        return _extract_json(resp.text or "")
                    except Exception:
                        why = _why_empty(resp)
                        self.last_error = f"{model}: empty or broken answer ({why})"
                        self.ctx.log.warning("v2 gemini %s gave an empty/broken answer (%s): %s", model, service, why)
                        break  # -> next model
        return None

    def generate(self, contents: list, service: str = "gemini_text", temperature: float = 0.3):
        """JSON answer for arbitrary contents (text + image parts) via the free-tier router."""
        if not self.available():
            return None
        return self._generate(contents, service, temperature, low_res=False)

    def text_json(self, prompt: str, service: str = "gemini_text", temperature: float = 0.2):
        if not self.available():
            return None
        return self._generate([prompt], service, temperature, low_res=False)

    def youtube_json(self, url: str, start: float, end: float, prompt: str, service: str = "gemini_watch",
                     temperature: float = 0.3, fps: float = 1.0):
        """Gemini watches a public YouTube video itself (picture + sound) between start and end seconds:
        nothing is downloaded. Free tier: about 8 hours of YouTube video per day (we track it)."""
        if not self.available():
            return None
        from google.genai import types
        meta = {"start_offset": f"{int(start)}s", "end_offset": f"{int(end)}s"}
        if fps:
            meta["fps"] = fps
        part = types.Part(file_data=types.FileData(file_uri=url), video_metadata=types.VideoMetadata(**meta))
        res = self._generate([part, prompt], service, temperature, low_res=True)
        if res is not None:
            k = f"ytwatch:{_pt_day()}"
            db.kv_set(self.ctx.db, k, str(float(db.kv_get(self.ctx.db, k, "0") or 0) + (end - start)))
        return res

    def youtube_seconds_left(self, daily_hours: float = 7.5) -> float:
        return max(0.0, daily_hours * 3600 - float(db.kv_get(self.ctx.db, f"ytwatch:{_pt_day()}", "0") or 0))

    def video_json(self, video: Path, prompt: str, service: str, temperature: float = 0.3,
                   fps: float | None = None):
        """Small files (<18 MB) go inline (optionally with a higher sampling fps); bigger ones via the File API."""
        if not self.available():
            return None
        from google.genai import types
        video = Path(video)
        size = video.stat().st_size
        if size < 18 * 1024 * 1024:
            data = video.read_bytes()
            part = None
            if fps:
                try:
                    part = types.Part(inline_data=types.Blob(data=data, mime_type="video/mp4"),
                                      video_metadata=types.VideoMetadata(fps=fps))
                except Exception:
                    part = None
            part = part or types.Part.from_bytes(data=data, mime_type="video/mp4")
            return self._generate([part, prompt], service, temperature, low_res=True)
        client = self._client()
        f = None
        try:
            f = client.files.upload(file=str(video), config={"mime_type": "video/mp4"})
            t0 = time.time()
            while getattr(f.state, "name", str(f.state)) == "PROCESSING" and time.time() - t0 < 600:
                time.sleep(4)
                f = client.files.get(name=f.name)
            if getattr(f.state, "name", str(f.state)) != "ACTIVE":
                self.last_error = f"file state {f.state}"
                return None
            return self._generate([f, prompt], service, temperature, low_res=True)
        except Exception as e:
            self.last_error = str(e)[:300]
            self.ctx.log.warning("v2 gemini upload failed: %s", str(e)[:200])
            return None
        finally:
            if f is not None:
                try:
                    client.files.delete(name=f.name)
                except Exception:
                    pass

    def videos_json(self, videos: list, labels: list[str], prompt: str, service: str, temperature: float = 0.3,
                    fps: float | None = None):
        """Several short videos in ONE request (one request instead of one per clip: saves the daily limit).
        Inline when they are small together, else each via the File API."""
        if not self.available() or not videos:
            return None
        from google.genai import types
        videos = [Path(v) for v in videos]
        inline = sum(v.stat().st_size for v in videos) < 18 * 1024 * 1024
        client = None if inline else self._client()
        uploaded = []
        try:
            contents: list = []
            for v, label in zip(videos, labels):
                contents.append(label)
                if inline:
                    data = v.read_bytes()
                    try:
                        part = types.Part(inline_data=types.Blob(data=data, mime_type="video/mp4"),
                                          video_metadata=types.VideoMetadata(fps=fps)) if fps else None
                    except Exception:
                        part = None
                    contents.append(part or types.Part.from_bytes(data=data, mime_type="video/mp4"))
                else:
                    f = client.files.upload(file=str(v), config={"mime_type": "video/mp4"})
                    uploaded.append(f)
                    t0 = time.time()
                    while getattr(f.state, "name", str(f.state)) == "PROCESSING" and time.time() - t0 < 600:
                        time.sleep(4)
                        f = client.files.get(name=f.name)
                    if getattr(f.state, "name", str(f.state)) != "ACTIVE":
                        self.last_error = f"file state {f.state}"
                        return None
                    contents.append(f)
            contents.append(prompt)
            return self._generate(contents, service, temperature, low_res=True)
        except Exception as e:
            self.last_error = str(e)[:300]
            self.ctx.log.warning("v2 gemini multi-video failed: %s", str(e)[:200])
            return None
        finally:
            for f in uploaded:
                try:
                    client.files.delete(name=f.name)
                except Exception:
                    pass


def _why_empty(resp) -> str:
    """finish reason / block reason of an answer that wasn't usable JSON."""
    try:
        fb = getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)
        if fb:
            return f"blocked: {getattr(fb, 'name', fb)}"
        c = (getattr(resp, "candidates", None) or [None])[0]
        fr = getattr(c, "finish_reason", None)
        return f"finish: {getattr(fr, 'name', fr)}" if fr else "no text"
    except Exception:
        return "no text"


def is_quota(err: str) -> bool:
    e = (err or "").lower()
    return "used up" in e or "per day" in e or "perday" in e


# ------------------------------------------------------------------------------------------------ meter (/status)
SERVICE_LABEL = {"gemini_watch": "watching parts", "gemini_judge": "judging clips", "gemini_text": "text",
                 "gemini_map": "short videos", "gemini_longmap": "long-video plans", "gemini_live": "live"}


def reset_in() -> str:
    """Time left until the free limits reset (midnight Pacific = ~1:30 pm IST)."""
    from datetime import timedelta
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    mins = int((nxt - now).total_seconds() // 60)
    return f"{mins // 60} h {mins % 60} min"


def usage(ctx) -> dict:
    """Today's Gemini use: YouTube hours, requests per service (with ClipFactory's caps), models used up."""
    V = v2cfg(ctx)
    L = V.get("longform", {})
    day = _pt_day()
    yt_h = float(db.kv_get(ctx.db, f"ytwatch:{day}", "0") or 0) / 3600
    rows = {r[0]: float(r[1] or 0) for r in ctx.db.execute(
        "SELECT service, used FROM budget WHERE day=? AND service LIKE 'gemini%'", (day,)).fetchall()}
    caps = V.get("budgets") or {}
    models = sorted({m for ms in (V.get("models") or {}).values() for m in ms if m})
    out = [m for m in models if db.kv_get(ctx.db, f"gemini_exhausted:{m}") == day]
    return {"yt_hours": yt_h, "yt_cap": float(L.get("youtube_hours_per_day", 7.5)),
            "services": {s: (int(rows.get(s, 0)), int(caps.get(s, 100))) for s in SERVICE_LABEL},
            "used_up": out, "all_models": models, "reset_in": reset_in()}


def meter(ctx) -> str:
    u = usage(ctx)
    lines = [f"🤖 Gemini today (free limits reset at 1:30 pm IST, in {u['reset_in']}):",
             f"• YouTube watching: {u['yt_hours']:.1f} / {u['yt_cap']:g} h"]
    busy = [f"{SERVICE_LABEL[s]} {used}/{cap}" for s, (used, cap) in u["services"].items() if used]
    lines.append("• Requests: " + (" · ".join(busy) if busy else "none yet"))
    full = [SERVICE_LABEL[s] for s, (used, cap) in u["services"].items() if used >= cap]
    if full:
        lines.append("• ClipFactory's own daily cap reached for: " + ", ".join(full))
    if u["used_up"]:
        left = len(u["all_models"]) - len(u["used_up"])
        lines.append(f"• Google's free limit used up: {', '.join(u['used_up'])}" +
                     (f" ({left} model(s) still free)" if left else " (all used up: work waits for the reset)"))
    return "\n".join(lines)


def why_stopped(ctx) -> str:
    """Plain words for the pause message: which limit stopped the watching."""
    u = usage(ctx)
    used, cap = u["services"].get("gemini_watch", (0, 0))
    if cap and used >= cap:
        return f"ClipFactory's daily cap of {cap} watch requests"
    if u["used_up"] and len(u["used_up"]) >= len(u["all_models"]):
        return "Google's free requests for every model"
    if u["yt_hours"] >= u["yt_cap"]:
        return f"the {u['yt_cap']:g} h of free YouTube watching (and the backup route too)"
    return "Google's free requests"
