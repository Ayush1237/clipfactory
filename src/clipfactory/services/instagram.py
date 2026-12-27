"""Instagram Graph API (Instagram Login flow by default). Reels publishing, comments, insights, token refresh."""
from __future__ import annotations

import json

import time
from datetime import timedelta

import requests

from ..context import Ctx
from ..util import iso, read_json, secrets_dir, utcnow, write_json


GRAPH_VERSION = "v26.0"


def explain(err) -> str:
    """Meta error + what to do, in plain words for the most common blockers."""
    txt = str(err)
    if "API access blocked" in txt or "5258005" in txt:
        return (txt + " -> Meta blocked API access for your app. Open developers.facebook.com, open your app, "
                "do what its Alerts ask (confirm account / verification), turn on 2-step login, then run "
                "IG_CONNECT.bat again.")
    if "restricted and cannot publish" in txt:
        return txt + " -> The Facebook account linked to Instagram is restricted. Check Facebook > Account status."
    return txt


def _version(v) -> str:
    """Meta retires Graph API versions ~2 years after release. Old configs said v21.0: never go below v24."""
    try:
        n = float(str(v or "").lstrip("vV"))
    except ValueError:
        return GRAPH_VERSION
    return f"v{n:.1f}" if n >= 24 else GRAPH_VERSION


class IGError(RuntimeError):
    pass


class IG:
    def __init__(self, ctx: Ctx, account: dict):
        self.ctx, self.account = ctx, account
        ic = ctx.cfg.get("instagram", {})
        self.host = ic.get("api_host", "https://graph.instagram.com").rstrip("/")
        self.ver = _version(ic.get("api_version"))
        self.secret_path = secrets_dir(ctx.cfg) / f"ig_{account['id']}.json"
        saved = read_json(self.secret_path, {}) or {}
        self.token = saved.get("token") or account.get("token", "")
        self.user_id = saved.get("user_id") or account.get("ig_user_id", "")
        if not self.token or not self.user_id:
            raise IGError(f"Instagram account {account['id']} missing token/user id")

    def _req(self, method: str, path: str, **params) -> dict:
        params["access_token"] = self.token
        url = f"{self.host}/{self.ver}/{path.lstrip('/')}"
        try:
            r = requests.request(method, url, params=params if method == "GET" else None,
                                 data=params if method != "GET" else None, timeout=60)
        except requests.RequestException as e:  # the message would quote the URL incl. access_token
            raise IGError(f"{method} {path}: network error ({type(e).__name__})") from None
        try:
            d = r.json()
        except ValueError:
            raise IGError(f"{method} {path}: HTTP {r.status_code} (not JSON)") from None
        if r.status_code >= 400 or "error" in d:
            raise IGError(f"{method} {path}: {explain(d.get('error', d))}")
        return d

    def publishing_limit(self) -> tuple[int, int]:
        d = self._req("GET", f"{self.user_id}/content_publishing_limit", fields="quota_usage,config")
        row = (d.get("data") or [{}])[0]
        return int(row.get("quota_usage", 0)), int((row.get("config") or {}).get("quota_total", 50))

    def create_reel(self, video_url: str, caption: str, cover_url: str | None = None,
                    thumb_offset_ms: int | None = None) -> str:
        p = {"media_type": "REELS", "video_url": video_url, "caption": caption[:2200], "share_to_feed": "true"}
        if cover_url:
            p["cover_url"] = cover_url
        elif thumb_offset_ms is not None:
            p["thumb_offset"] = str(int(thumb_offset_ms))
        return self._req("POST", f"{self.user_id}/media", **p)["id"]

    def search_audio(self, query: str | None = None, audio_type: str = "music") -> list[dict]:
        """Instagram's own licensed music (Audio API, Facebook-Login connection only). No query = trending."""
        params = {"audio_type": audio_type, "user_id": self.user_id}
        if query:
            params["search_query"] = query
        d = self._req("GET", "ig_audio", **params)
        items = d.get("audio") or d.get("data") or []
        return [{"audio_id": str(a.get("audio_id") or a.get("id")), "title": a.get("title") or "",
                 "artist": a.get("display_artist") or a.get("ig_username") or "",
                 "ms": int(a.get("duration_in_ms") or 0)} for a in items if a.get("audio_id") or a.get("id")]

    def create_reel_resumable(self, path, caption: str, thumb_offset_ms: int | None = None,
                              collaborators: list[str] | None = None, trial: bool = False,
                              audio: dict | None = None, poll: list[str] | None = None,
                              comment_prompt: bool = False) -> str:
        """Direct upload from this computer (no public URL / R2 needed): Meta resumable upload.
        1) create a REELS container with upload_type=resumable  2) POST the file bytes to the rupload URI."""
        from pathlib import Path as _P
        p = {"media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200], "share_to_feed": "true"}
        if thumb_offset_ms is not None:
            p["thumb_offset"] = str(int(thumb_offset_ms))
        if collaborators:  # invite up to 3 creators: the reel also shows on their profile once they accept
            p["collaborators"] = ",".join(c.lstrip("@").strip() for c in collaborators[:3] if c.strip())
        if trial:  # Trial Reel: non-followers first, auto-shown to followers if it performs
            p["trial_params"] = json.dumps({"graduation_strategy": "SS_PERFORMANCE"})
        if audio and audio.get("audio_id"):  # Instagram attaches its own licensed song (not baked into the file)
            p["audio_configuration"] = json.dumps({"audio_id": str(audio["audio_id"]),
                                                   "audio_volume": int(audio.get("audio_volume") or 40),
                                                   "video_volume": int(audio.get("video_volume") or 100)})
        if poll and len(poll) >= 2:  # caption add-on: the caption's question + 2-4 tap answers
            p["poll_attachment"] = json.dumps({f"option_{k}": o[:25] for k, o in zip("abcd", poll[:4])})
        elif comment_prompt:
            p["is_comment_prompt_used"] = "true"
        self.dropped: list[str] = []
        d = None
        for _ in range(4):
            try:
                d = self._req("POST", f"{self.user_id}/media", **p)
                break
            except IGError as e:
                msg = str(e).lower()
                # an optional extra this account/upload can't use: drop it and post anyway (never lose the post)
                order = ("poll_attachment", "is_comment_prompt_used", "audio_configuration", "trial_params")
                named = {"poll_attachment": ("poll",), "is_comment_prompt_used": ("comment_prompt", "comment prompt"),
                         "audio_configuration": ("audio",), "trial_params": ("trial",)}
                extra = next((k for k in order if k in p and (k in msg or any(w in msg for w in named[k]))), None)
                if not extra and ("invalid parameter" in msg or "unsupported" in msg):
                    extra = next((k for k in order if k in p), None)  # unnamed: drop the least important first
                if not extra:
                    raise
                p.pop(extra, None)
                self.dropped.append(extra)
        if d is None:
            raise IGError("could not create the reel container")
        cid = d["id"]
        uri = d.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{self.ver}/{cid}"
        size = _P(path).stat().st_size
        with open(path, "rb") as f:
            r = requests.post(uri, data=f, timeout=900, headers={
                "Authorization": f"OAuth {self.token}", "offset": "0", "file_size": str(size)})
        try:
            body = r.json()
        except ValueError:
            body = {"raw": r.text[:300]}
        if r.status_code >= 400 or (isinstance(body, dict) and body.get("success") is False) or "error" in body:
            raise IGError(f"resumable upload failed ({r.status_code}): {body}")
        return cid

    def wait(self, container_id: str, timeout_s: int = 600) -> None:
        t0 = time.time()
        while time.time() - t0 < timeout_s:
            d = self._req("GET", container_id, fields="status_code,status")
            st = d.get("status_code")
            if st == "FINISHED":
                return
            if st in ("ERROR", "EXPIRED"):
                raise IGError(f"container {container_id} {st}: {d.get('status', '')}")
            time.sleep(10)
        raise IGError(f"container {container_id} timed out")

    def publish(self, container_id: str) -> str:
        return self._req("POST", f"{self.user_id}/media_publish", creation_id=container_id)["id"]

    def permalink(self, media_id: str) -> str:
        return self._req("GET", media_id, fields="permalink").get("permalink", "")

    def comment(self, media_id: str, text: str) -> None:
        self._req("POST", f"{media_id}/comments", message=text)

    def recent_media(self, limit: int = 10) -> list[dict]:
        return self._req("GET", f"{self.user_id}/media", fields="id,caption,timestamp,permalink",
                         limit=limit).get("data", [])

    def insights(self, media_id: str, metrics: list[str]) -> dict:
        out = {}
        bad = set(self.ctx.cfg.get("_ig_bad_metrics", []))
        for m in metrics:
            if m in bad:
                continue
            try:
                d = self._req("GET", f"{media_id}/insights", metric=m)
                for row in d.get("data", []):
                    vals = row.get("values") or [{}]
                    out[row["name"]] = vals[0].get("value", row.get("total_value", {}).get("value"))
            except IGError as e:
                if "metric" in str(e).lower():
                    self.ctx.cfg.setdefault("_ig_bad_metrics", []).append(m)
        return out

    def refresh_token(self) -> str:
        """Long-lived token refresh (Instagram Login). Valid ~60 days."""
        r = requests.get(f"{self.host}/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": self.token}, timeout=30)
        d = r.json()
        if "access_token" not in d:
            raise IGError(f"token refresh failed: {d}")
        self.token = d["access_token"]
        expires = utcnow() + timedelta(seconds=int(d.get("expires_in", 5184000)))
        write_json(self.secret_path, {"token": self.token, "user_id": self.user_id, "expires_at": iso(expires)})
        return iso(expires)
