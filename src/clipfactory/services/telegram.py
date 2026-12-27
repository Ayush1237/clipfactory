"""Minimal Telegram Bot API client (requests only). All functions no-op if not configured."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import requests

API = "https://api.telegram.org/bot{token}/{method}"


def _token() -> str:
    return os.environ.get("TELEGRAM_BOT_TOKEN", "")


def owner() -> str:
    return os.environ.get("TELEGRAM_OWNER_CHAT_ID", "")


def configured() -> bool:
    return bool(_token() and owner())


QUIET = ("sendMessage", "sendVideo", "sendPhoto", "sendMediaGroup", "sendDocument")


def _quiet_now() -> bool:
    """23:00-08:00 local: messages arrive silently (no buzzing at night). TELEGRAM_QUIET_HOURS=off to disable."""
    if os.environ.get("TELEGRAM_QUIET_HOURS", "").lower() in ("off", "0", "no"):
        return False
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        h = datetime.now(ZoneInfo(os.environ.get("CLIPFACTORY_TZ", "Asia/Kolkata"))).hour
        return h >= 23 or h < 8
    except Exception:
        return False


def call(method: str, files=None, http_timeout: int = 60, **params):
    if not _token():
        return None
    if method in QUIET and "disable_notification" not in params and _quiet_now():
        params["disable_notification"] = True
    from ..redact import redact
    for k in ("text", "caption"):
        if isinstance(params.get(k), str):
            params[k] = redact(params[k])
    for k, v in list(params.items()):
        if isinstance(v, (dict, list)):
            params[k] = json.dumps(v)
    try:
        r = requests.post(API.format(token=_token(), method=method), data=params, files=files, timeout=http_timeout)
        return r.json()
    except requests.RequestException:
        return None


Buttons = list[list[tuple[str, str]]]


def kb(buttons: Buttons | None) -> dict:
    """Inline keyboard. A button whose data starts with http(s) becomes a link button."""
    rows = []
    for row in buttons or []:
        rows.append([{"text": t, "url": d} if d.startswith(("http://", "https://")) else
                     {"text": t, "callback_data": d[:64]} for t, d in row])
    return {"inline_keyboard": rows}


def reply_kb(rows: list[list[str]], placeholder: str = "") -> dict:
    """The always-visible button panel under the typing box."""
    return {"keyboard": [[{"text": t} for t in r] for r in rows], "resize_keyboard": True, "is_persistent": True,
            "input_field_placeholder": placeholder[:64]}


def _chunks(text: str, size: int = 4000) -> list[str]:
    text = text or "-"
    out = []
    while len(text) > size:
        cut = text.rfind("\n", 0, size)
        cut = cut if cut > size // 2 else size
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    return out + [text]


def send(text: str, buttons: Buttons | None = None, chat_id: str | None = None, keyboard: dict | None = None):
    """Send a message (long text is split). Returns the API result of the last part (has message_id)."""
    if not configured():
        return None
    res = None
    parts = _chunks(text)
    for i, part in enumerate(parts):
        params = {"chat_id": chat_id or owner(), "text": part, "disable_web_page_preview": True}
        last = i == len(parts) - 1
        if last and buttons:
            params["reply_markup"] = kb(buttons)
        elif last and keyboard:
            params["reply_markup"] = keyboard
        res = call("sendMessage", **params)
    return res


def msg_id(res) -> int | None:
    return (res or {}).get("result", {}).get("message_id") if isinstance(res, dict) and res.get("ok") else None


def edit(message_id: int, text: str, buttons: Buttons | None = None, chat_id: str | None = None):
    """Replace a message's text and buttons in place (menus update instead of spamming the chat)."""
    if not configured() or not message_id:
        return None
    return call("editMessageText", chat_id=chat_id or owner(), message_id=message_id, text=_chunks(text)[0],
                disable_web_page_preview=True, reply_markup=kb(buttons))


def edit_caption(message_id: int, caption: str, buttons: Buttons | None = None, chat_id: str | None = None):
    if not configured() or not message_id:
        return None
    return call("editMessageCaption", chat_id=chat_id or owner(), message_id=message_id, caption=caption[:1000],
                reply_markup=kb(buttons))


def remove_buttons(message_id: int, chat_id: str | None = None):
    if not configured() or not message_id:
        return None
    return call("editMessageReplyMarkup", chat_id=chat_id or owner(), message_id=message_id,
                reply_markup={"inline_keyboard": []})


def answer(callback_id: str, text: str = "", alert: bool = False):
    return call("answerCallbackQuery", callback_query_id=callback_id, text=(text or "")[:190], show_alert=alert)


def typing(action: str = "typing"):
    if configured():
        call("sendChatAction", chat_id=owner(), action=action, http_timeout=10)


def set_commands(commands: list[tuple[str, str]]) -> bool:
    """The list Telegram shows when you type '/' (and in the Menu button), with a description per command."""
    if not configured():
        return False
    cmds = [{"command": c, "description": d[:256]} for c, d in commands]
    ok = bool((call("setMyCommands", commands=cmds) or {}).get("ok"))
    call("setMyCommands", commands=cmds, scope={"type": "chat", "chat_id": int(owner()) if owner().lstrip("-").isdigit()
                                                 else owner()})
    call("setChatMenuButton", chat_id=owner(), menu_button={"type": "commands"})
    return ok


def download(file_id: str, out: Path) -> Path | None:
    """Download a file someone sent to the bot (voice note, zip, screenshot). Bots can fetch up to 20 MB."""
    if not configured():
        return None
    info = call("getFile", file_id=file_id) or {}
    fp = (info.get("result") or {}).get("file_path")
    if not fp:
        return None
    r = requests.get(f"https://api.telegram.org/file/bot{_token()}/{fp}", timeout=120)
    if r.status_code != 200:
        return None
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(r.content)
    return out


def send_video(path: Path, caption: str = "", buttons=None):
    if not configured():
        return None
    params = {"chat_id": owner(), "caption": caption[:1000], "supports_streaming": True}
    if buttons:
        params["reply_markup"] = kb(buttons)
    with open(path, "rb") as f:
        return call("sendVideo", files={"video": f}, http_timeout=300, **params)


def send_photo(path: Path, caption: str = "", buttons=None):
    if not configured():
        return None
    params = {"chat_id": owner(), "caption": caption[:1000]}
    if buttons:
        params["reply_markup"] = kb(buttons)
    with open(path, "rb") as f:
        return call("sendPhoto", files={"photo": f}, **params)


def send_document(path: Path, caption: str = "", buttons=None):
    """A file as-is (no Telegram compression): e.g. a profile picture to save and upload."""
    if not configured():
        return None
    params = {"chat_id": owner(), "caption": caption[:1000]}
    if buttons:
        params["reply_markup"] = kb(buttons)
    with open(path, "rb") as f:
        return call("sendDocument", files={"document": f}, **params)


def send_album(paths: list[Path], caption: str = "", kind: str = "photo"):
    """Up to 10 photos (or files: kind="document") as one album, in order. Caption goes on the first one."""
    if not configured() or not paths:
        return None
    res = None
    for start in range(0, len(paths), 10):
        handles, files, media = [], {}, []
        try:
            for i, p in enumerate(paths[start:start + 10]):
                f = open(p, "rb")
                handles.append(f)
                files[f"f{i}"] = f
                m = {"type": kind, "media": f"attach://f{i}"}
                if i == 0 and start == 0 and caption:
                    m["caption"] = caption[:1000]
                media.append(m)
            if len(media) == 1:  # an album needs 2+; a single one goes as a normal photo/file
                handles[0].seek(0)
                method, field = ("sendPhoto", "photo") if kind == "photo" else ("sendDocument", "document")
                res = call(method, files={field: handles[0]}, chat_id=owner(), caption=media[0].get("caption", ""))
            else:
                res = call("sendMediaGroup", files=files, http_timeout=300, chat_id=owner(), media=media)
        finally:
            for f in handles:
                f.close()
    return res


def _u16(s: str) -> int:
    return len(s.encode("utf-16-le")) // 2


def send_copyable(header: str, body: str, buttons: Buttons | None = None):
    """A header + a block of text that copies with one tap (Telegram 'pre' block), e.g. a caption to paste."""
    if not configured():
        return None
    from ..redact import redact
    header, body = redact(header or ""), redact(body or "-")[:3900 - len(header or "")]
    text = f"{header}\n\n{body}" if header else body
    params = {"chat_id": owner(), "text": text, "disable_web_page_preview": True,
              "entities": [{"type": "pre", "offset": _u16(f"{header}\n\n") if header else 0, "length": _u16(body)}]}
    if buttons:
        params["reply_markup"] = kb(buttons)
    res = call("sendMessage", **params)
    if isinstance(res, dict) and not res.get("ok"):  # old app / odd text: plain message instead
        res = send(text, buttons)
    return res


_last_alert: dict[str, float] = {}


def alert(kind: str, text: str, every_s: int = 3600):
    """Rate-limited alert (max one per kind per hour)."""
    now = time.time()
    if now - _last_alert.get(kind, 0) < every_s:
        return
    _last_alert[kind] = now
    send(f"⚠️ {text}")
