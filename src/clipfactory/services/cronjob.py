"""cron-job.org client (free hosted timer): fires ONE HTTPS request at an exact time, even when this laptop is off.
Used to call Instagram's media_publish for reels that were uploaded ahead of time."""
from __future__ import annotations

import time
from datetime import datetime, timedelta

import requests

API = "https://api.cron-job.org"
_LAST_CREATE = [0.0]


class CronError(RuntimeError):
    pass


class CronJobs:
    def __init__(self, api_key: str, timeout: int = 30):
        if not api_key:
            raise CronError("CRONJOB_API_KEY missing")
        self.h = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        self.timeout = timeout

    def _call(self, method: str, path: str, json=None) -> dict:
        r = requests.request(method, f"{API}{path}", headers=self.h, json=json, timeout=self.timeout)
        if r.status_code >= 400:
            raise CronError(f"{method} {path}: {r.status_code} {r.text[:200]}")
        try:
            return r.json()
        except ValueError:
            return {}

    def create_once(self, when_local: datetime, tz: str, url: str, body: str, title: str,
                    method: int = 1, headers: dict | None = None) -> int:
        """One-shot job at `when_local` (aware or naive in `tz`). Expires 1 h later so it never repeats."""
        wait = 13.0 - (time.time() - _LAST_CREATE[0])   # API: max 5 creates per minute
        if wait > 0:
            time.sleep(wait)
        exp = when_local + timedelta(hours=1)
        job = {"url": url, "enabled": True, "title": title[:100], "saveResponses": True, "requestTimeout": 30,
               "requestMethod": method,
               "extendedData": {"headers": headers or {"Content-Type": "application/x-www-form-urlencoded"},
                                "body": body},
               "notification": {"onFailure": True, "onFailureCount": 1, "onSuccess": False, "onDisable": False},
               "schedule": {"timezone": tz, "expiresAt": int(exp.strftime("%Y%m%d%H%M%S")),
                            "hours": [when_local.hour], "minutes": [when_local.minute], "mdays": [when_local.day],
                            "months": [when_local.month], "wdays": [-1]}}
        out = self._call("PUT", "/jobs", {"job": job})
        _LAST_CREATE[0] = time.time()
        if "jobId" not in out:
            raise CronError(f"create failed: {out}")
        return int(out["jobId"])

    def delete(self, job_id: int) -> None:
        try:
            self._call("DELETE", f"/jobs/{int(job_id)}")
        except CronError as e:
            if " 404 " not in str(e):
                raise

    def get(self, job_id: int) -> dict:
        return self._call("GET", f"/jobs/{int(job_id)}").get("jobDetails", {})
