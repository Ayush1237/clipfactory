"""Never let a key or token reach a log file or a Telegram message.

Covers: any value of a secret-looking environment variable (TOKEN/KEY/SECRET/PASSWORD/HEALTHCHECK...),
access_token=... in URLs, Meta tokens (EAA...), Google API keys (AIza...), Telegram bot tokens, Bearer headers.
"""
from __future__ import annotations

import logging
import os
import re

_PATTERNS = [
    re.compile(r"(access_token|token|key|client_secret|refresh_token)=([^&\s'\"]{8,})", re.I),
    re.compile(r"\bEAA[A-Za-z0-9]{20,}"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"\b\d{8,10}:[A-Za-z0-9_\-]{30,}"),          # Telegram bot token
    re.compile(r"(Bearer|OAuth)\s+[A-Za-z0-9._\-]{16,}", re.I),
    re.compile(r"\bya29\.[A-Za-z0-9._\-]{20,}"),            # Google OAuth access token
]
_SECRET_ENV = re.compile(r"(TOKEN|KEY|SECRET|PASSWORD|HEALTHCHECK|CRONJOB)", re.I)


def _env_secrets() -> list[str]:
    return sorted({v for k, v in os.environ.items() if _SECRET_ENV.search(k) and v and len(v) >= 12},
                  key=len, reverse=True)


def redact(text) -> str:
    if text is None:
        return text
    s = str(text)
    for v in _env_secrets():
        if v in s:
            s = s.replace(v, "***")
    s = _PATTERNS[0].sub(lambda m: f"{m.group(1)}=***", s)
    for p in _PATTERNS[1:]:
        s = p.sub("***", s)
    return s


class RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        clean = redact(msg)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if clean != msg or record.args:
            record.msg, record.args = clean, None
        return True
