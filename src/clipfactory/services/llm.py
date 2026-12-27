"""Gemini JSON calls with budget + graceful fallback (returns None if unavailable)."""
from __future__ import annotations

import json
import os
import re

from .. import db
from ..context import Ctx


def _extract_json(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?|```$", "", text, flags=re.M).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, flags=re.S)
        if m:
            return json.loads(m.group(1))
        raise


class LLM:
    def __init__(self, ctx: Ctx):
        self.ctx = ctx
        self.key = os.environ.get("GEMINI_API_KEY", "")
        self.model = ctx.cfg.get("llm", {}).get("model_fast", "gemini-flash-latest")
        self.cap = ctx.cfg.get("budgets", {}).get("llm_calls", 60)
        self._client = None

    def available(self) -> bool:
        if not self.key:
            return False
        try:
            import google.genai  # noqa: F401
            return True
        except ImportError:
            self.ctx.log.warning("google-genai not installed; LLM disabled")
            return False

    def _call(self, prompt: str, temperature: float, images: list | None = None) -> str:
        from google import genai
        if self._client is None:
            from google.genai import types as _t
            self._client = genai.Client(api_key=self.key, http_options=_t.HttpOptions(timeout=120_000))
        contents: list = [prompt]
        if images:
            from google.genai import types
            for img in images:
                contents.append(types.Part.from_bytes(data=open(img, "rb").read(), mime_type="image/jpeg"))
        resp = self._client.models.generate_content(
            model=self.model, contents=contents if images else prompt,
            config={"response_mime_type": "application/json", "temperature": temperature})
        return resp.text or ""

    def _routed(self, prompt: str, temperature: float, images: list | None):
        """Free-tier aware path (v2 router): Flash-Lite models, quota memory, spacing, fallbacks."""
        from ..v2 import enabled
        from ..v2.gemini import Gemini
        if not enabled(self.ctx):
            return False, None
        g = Gemini(self.ctx)
        contents: list = [prompt]
        if images:
            from google.genai import types
            for img in images:
                contents.append(types.Part.from_bytes(data=open(img, "rb").read(), mime_type="image/jpeg"))
        return True, g.generate(contents, "gemini_judge" if images else "gemini_text", temperature)

    def json(self, prompt: str, temperature: float = 0.4, retries: int = 1, images: list | None = None,
             service: str = "llm", cap: int | None = None):
        if not self.available():
            return None
        if not db.spend(self.ctx.db, service, 1, cap if cap is not None else self.cap):
            self.ctx.log.warning("%s daily cap reached", service)
            return None
        try:
            used, out = self._routed(prompt, temperature, images)
        except Exception as e:
            self.ctx.log.warning("LLM router failed: %s", str(e)[:200])
            used, out = True, None
        if used:
            return out
        for attempt in range(retries + 1):
            try:
                return _extract_json(self._call(prompt, temperature, images))
            except Exception as e:  # network, quota, bad json
                self.ctx.log.warning("LLM call failed (attempt %d): %s", attempt + 1, str(e)[:300])
        return None

    def text(self, prompt: str) -> str | None:
        out = self.json(prompt + '\n\nReturn JSON: {"text": "..."}', temperature=0.6)
        return out.get("text") if isinstance(out, dict) else None
