"""YouTube: public Data API (API key, for discovery) + per-channel OAuth client (upload, analytics, branding).
All metered calls go through db.spend('youtube', units, cap)."""
from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import requests

from .. import db
from ..context import Ctx
from ..util import secrets_dir

API = "https://www.googleapis.com/youtube/v3"
SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/yt-analytics.readonly",
]
COST = {"list": 1, "search": 100, "insert": 1600, "write": 50}


class QuotaExceeded(RuntimeError):
    pass


def _cap(ctx: Ctx) -> int:
    return int(ctx.cfg.get("budgets", {}).get("youtube_units", 9500))


def _spend(ctx: Ctx, units: int):
    if not db.spend(ctx.db, "youtube", units, _cap(ctx)):
        raise QuotaExceeded(f"YouTube daily budget reached (needs {units})")


class YTPublic:
    """Read-only, API-key based."""

    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.key = os.environ.get("YT_API_KEY", "")

    def _get(self, path: str, units: int = 1, **params) -> dict:
        _spend(self.ctx, units)
        params["key"] = self.key
        r = requests.get(f"{API}/{path}", params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def uploads_playlist(self, channel_id: str) -> str:
        k = f"uploads_pl:{channel_id}"
        cached = db.kv_get(self.ctx.db, k)
        if cached:
            return cached
        items = self._get("channels", part="contentDetails", id=channel_id).get("items", [])
        if not items:
            raise ValueError(f"channel not found: {channel_id}")
        pl = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        db.kv_set(self.ctx.db, k, pl)
        return pl

    def playlist_recent(self, playlist_id: str, n: int = 15) -> list[str]:
        d = self._get("playlistItems", part="contentDetails", playlistId=playlist_id, maxResults=min(n, 50))
        return [i["contentDetails"]["videoId"] for i in d.get("items", [])]

    def videos(self, ids: list[str]) -> list[dict]:
        out = []
        for i in range(0, len(ids), 50):
            d = self._get("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]))
            out += d.get("items", [])
        return out

    def search(self, q: str, published_after: str, region: str = "IN", n: int = 25) -> list[dict]:
        d = self._get("search", units=COST["search"], part="snippet", q=q, type="video", order="viewCount",
                      publishedAfter=published_after, regionCode=region, maxResults=n)
        return d.get("items", [])


def oauth_creds(ctx: Ctx, account_id: str):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    path = secrets_dir(ctx.cfg) / f"yt_{account_id}.json"
    if not path.exists():
        raise RuntimeError(f"missing {path}; run: python scripts/yt_oauth.py {account_id}")
    # the scopes the login actually granted (a phone/device login has no Analytics scope; forcing it breaks refresh)
    creds = Credentials.from_authorized_user_file(str(path))
    if not creds.valid and creds.refresh_token:
        creds.refresh(Request())
        path.write_text(creds.to_json(), encoding="utf-8")
    return creds


class YTChannel:
    """Authenticated client for one channel (account)."""

    def __init__(self, ctx: Ctx, account: dict):
        from googleapiclient.discovery import build
        self.ctx, self.account = ctx, account
        creds = oauth_creds(ctx, account["id"])
        self.yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
        self._creds = creds

    def upload(self, path: Path, title: str, description: str, tags: list[str], privacy: str = "public") -> str:
        from googleapiclient.http import MediaFileUpload
        _spend(self.ctx, COST["insert"])
        body = {"snippet": {"title": title[:100], "description": description[:4900], "tags": tags[:30],
                            "categoryId": str(self.account.get("category_id", 20))},
                "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": False}}
        media = MediaFileUpload(str(path), mimetype="video/mp4", chunksize=8 * 1024 * 1024, resumable=True)
        req = self.yt.videos().insert(part="snippet,status", body=body, media_body=media)
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        return resp["id"]

    def set_privacy(self, video_id: str, privacy: str = "public") -> None:
        _spend(self.ctx, COST["write"])
        self.yt.videos().update(part="status", body={"id": video_id, "status": {
            "privacyStatus": privacy, "selfDeclaredMadeForKids": False}}).execute()

    def set_thumbnail(self, video_id: str, image: Path) -> bool:
        from googleapiclient.http import MediaFileUpload
        _spend(self.ctx, COST["write"])
        self.yt.thumbnails().set(videoId=video_id, media_body=MediaFileUpload(str(image), mimetype="image/jpeg")).execute()
        return True

    def delete(self, video_id: str) -> None:
        _spend(self.ctx, COST["write"])
        self.yt.videos().delete(id=video_id).execute()

    def comment(self, video_id: str, text: str) -> None:
        _spend(self.ctx, COST["write"])
        self.yt.commentThreads().insert(part="snippet", body={"snippet": {
            "videoId": video_id, "topLevelComment": {"snippet": {"textOriginal": text}}}}).execute()

    def ensure_playlist(self, title: str) -> str:
        k = f"yt_playlist:{self.account['id']}:{title}"
        pid = db.kv_get(self.ctx.db, k)
        if pid:
            return pid
        _spend(self.ctx, COST["write"])
        pid = self.yt.playlists().insert(part="snippet,status", body={
            "snippet": {"title": title}, "status": {"privacyStatus": "public"}}).execute()["id"]
        db.kv_set(self.ctx.db, k, pid)
        return pid

    def add_to_playlist(self, playlist_id: str, video_id: str) -> None:
        _spend(self.ctx, COST["write"])
        self.yt.playlistItems().insert(part="snippet", body={"snippet": {
            "playlistId": playlist_id, "resourceId": {"kind": "youtube#video", "videoId": video_id}}}).execute()

    def update_meta(self, video_id: str, title: str | None = None, description: str | None = None) -> None:
        """Change a posted video's title and/or description (owner edit from Telegram)."""
        _spend(self.ctx, COST["list"] + COST["write"])
        items = self.yt.videos().list(part="snippet", id=video_id).execute().get("items", [])
        if not items:
            raise RuntimeError("video not found on the channel")
        sn = items[0]["snippet"]
        if title:
            sn["title"] = title[:100]
        if description:
            sn["description"] = description[:4900]
        self.yt.videos().update(part="snippet", body={"id": video_id, "snippet": {
            k: sn[k] for k in ("title", "description", "categoryId", "tags") if k in sn}}).execute()

    def update_description(self, video_id: str, description: str) -> None:
        _spend(self.ctx, COST["list"] + COST["write"])
        items = self.yt.videos().list(part="snippet", id=video_id).execute().get("items", [])
        if not items:
            return
        sn = items[0]["snippet"]
        sn["description"] = description[:4900]
        self.yt.videos().update(part="snippet", body={"id": video_id, "snippet": {
            k: sn[k] for k in ("title", "description", "categoryId", "tags") if k in sn}}).execute()

    def stats(self, ids: list[str]) -> dict[str, dict]:
        out = {}
        for i in range(0, len(ids), 50):
            _spend(self.ctx, 1)
            for it in self.yt.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute().get("items", []):
                out[it["id"]] = it["statistics"]
        return out

    def analytics(self, ids: list[str], start: date, end: date) -> dict[str, dict]:
        from googleapiclient.discovery import build
        if "yt-analytics" not in " ".join(getattr(self._creds, "scopes", None) or SCOPES):
            return {}  # phone (device) login: YouTube Analytics isn't available, public stats still are
        ya = build("youtubeAnalytics", "v2", credentials=self._creds, cache_discovery=False)
        metrics = "views,averageViewPercentage,averageViewDuration,likes,comments,shares,subscribersGained"
        out = {}
        for i in range(0, len(ids), 40):
            r = ya.reports().query(ids="channel==MINE", startDate=start.isoformat(), endDate=end.isoformat(),
                                   metrics=metrics, dimensions="video",
                                   filters="video==" + ",".join(ids[i:i + 40])).execute()
            cols = [c["name"] for c in r.get("columnHeaders", [])]
            for row in r.get("rows", []):
                d = dict(zip(cols, row))
                out[d["video"]] = d
        return out

    def set_banner(self, image: Path) -> None:
        from googleapiclient.http import MediaFileUpload
        _spend(self.ctx, COST["write"] * 2 + 1)
        url = self.yt.channelBanners().insert(media_body=MediaFileUpload(str(image), mimetype="image/jpeg")
                                              ).execute()["url"]
        ch = self.yt.channels().list(part="brandingSettings", mine=True).execute()["items"][0]
        bs = ch["brandingSettings"]
        bs.setdefault("image", {})["bannerExternalUrl"] = url
        self.yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": bs}).execute()

    def update_channel_basics(self, description: str, keywords: str, country: str | None = None,
                              language: str | None = None) -> None:
        """About text, keywords, country, default language (the channel name can't be changed by apps)."""
        _spend(self.ctx, COST["write"] + 1)
        ch = self.yt.channels().list(part="brandingSettings", mine=True).execute()["items"][0]
        bs = ch["brandingSettings"]
        c = bs.setdefault("channel", {})
        c.update({"description": description[:1000], "keywords": keywords[:500]})
        if country:
            c["country"] = country
        if language:
            c["defaultLanguage"] = language
        bs.pop("image", None)
        self.yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": bs}).execute()

    def set_watermark(self, image: Path) -> None:
        """Your logo in the corner of every video (YouTube shows it as a subscribe button)."""
        from googleapiclient.http import MediaFileUpload
        _spend(self.ctx, COST["write"])
        cid = self.yt.channels().list(part="id", mine=True).execute()["items"][0]["id"]
        self.yt.watermarks().set(channelId=cid, body={
            "timing": {"type": "offsetFromStart", "offsetMs": 0},
            "position": {"type": "corner", "cornerPosition": "bottomRight"}},
            media_body=MediaFileUpload(str(image), mimetype="image/png")).execute()

    def update_channel_text(self, description: str, keywords: str) -> None:
        _spend(self.ctx, COST["write"] + 1)
        ch = self.yt.channels().list(part="brandingSettings", mine=True).execute()["items"][0]
        bs = ch["brandingSettings"]
        bs.setdefault("channel", {}).update({"description": description[:1000], "keywords": keywords[:500]})
        bs.pop("image", None)
        self.yt.channels().update(part="brandingSettings", body={"id": ch["id"], "brandingSettings": bs}).execute()


def save_oauth_token(cfg: dict, account_id: str, creds) -> Path:
    p = secrets_dir(cfg) / f"yt_{account_id}.json"
    p.write_text(creds.to_json(), encoding="utf-8")
    return p


def client_secrets_path(cfg: dict) -> Path:
    return secrets_dir(cfg) / "google_client.json"


__all__ = ["YTPublic", "YTChannel", "QuotaExceeded", "SCOPES", "oauth_creds", "save_oauth_token",
           "client_secrets_path", "json"]
