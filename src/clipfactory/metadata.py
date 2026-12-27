"""Titles, captions, descriptions, hashtags. Keeps captions unique per account.

v3.2: the Gemini judge writes a real caption for every clip (context + curiosity + a question to drive comments).
Instagram counts at most 5 hashtags (since Dec 2025), so we send at most 5: 2 clip-specific (from Gemini) + the
best core tags + a rotating pool tag. Series get "Part n" and a follow-for-next line.
"""
from __future__ import annotations

import difflib
import json
import re

from . import safety
from .util import seeded

DEFAULT_TEMPLATES = ["{hook} 🔥\n\n{title}\n\n🎥 Credit: {channel}"]
TYPE_EMOJI = {"fight": "💥", "skill": "🎯", "funny": "😂", "fail": "💀", "rage": "😤", "reaction": "😱",
              "wholesome": "🥹", "story": "🎬", "mission": "🎯", "other": "🔥", "compilation": "🔥"}
QUESTIONS = ["Tum hote toh kya karte? 👇", "Isse better kisne kiya hai? 👇", "Rate karo 1-10 👇",
             "Part 2 chahiye? Comment karo 🔥", "Kaun sa moment best tha? 👇"]


def _clean(text: str, banned: list[str]) -> str:
    for b in banned:
        text = re.sub(re.escape(b), "", text, flags=re.I)
    return re.sub(r"[ \t]+", " ", text).strip()


def _tag(t: str) -> str:
    t = re.sub(r"[^\w]", "", str(t).lstrip("#").lower(), flags=re.UNICODE)
    return f"#{t}" if t else ""


def hashtags(prof: dict, account_id: str, salt: str, n_extra: int = 4, specific: list[str] | None = None,
             max_tags: int = 5) -> list[str]:
    """At most `max_tags` (Instagram ignores/penalises more than 5). Clip-specific first, then core, then pool."""
    h = prof.get("hashtags", {})
    core = list(h.get("core", []))
    pool = list(h.get("pool", []))
    rng = seeded(account_id, salt)
    rng.shuffle(pool)
    out: list[str] = []
    for t in [*(specific or [])[:2], *core[:2], *pool[:n_extra], *core[2:]]:
        t = _tag(t)
        if t and t.lower() not in (x.lower() for x in out):
            out.append(t)
        if len(out) >= max_tags:
            break
    return out


def _llm_caption(ctx, hook: str, title: str, kind: str) -> str:
    """Fallback when the clip was not judged (judge quota used up): one cheap Flash-Lite text call."""
    if ctx.dry_run:
        return ""
    try:
        from .v2.gemini import Gemini
        gem = Gemini(ctx)
        if not gem.available("gemini_text"):
            return ""
        res = gem.text_json(
            "Write an Instagram caption for an Indian gaming reel. Roman Hinglish, 1-2 short punchy lines that add "
            "context and curiosity (do not repeat the hook word for word), then one question that makes people "
            "comment. Max 180 characters, 1-2 emoji, no hashtags.\n"
            f"Reel type: {kind}. On-screen hook: \"{hook}\". Title: \"{title}\".\n"
            'Return JSON only: {"caption":"..."}', service="gemini_text", temperature=0.7)
        return str((res or {}).get("caption") or "").strip() if isinstance(res, dict) else ""
    except Exception as e:  # never block posting on a caption
        ctx.log.info("caption LLM fallback failed: %s", str(e)[:200])
        return ""


def build(ctx, clip, source, acc: dict, prof: dict, render_id: int, live: bool = False,
          hook: str | None = None, edits: dict | None = None) -> dict:
    ed = edits or {}
    banned = ctx.cfg.get("safety", {}).get("banned_words", [])
    try:
        feats = json.loads(clip["features"] or "{}")
    except (TypeError, json.JSONDecodeError):
        feats = {}
    channel = source["channel_name"] or "original creator"
    hook = safety.mask(_clean(hook or clip["hook_text"] or "", banned))
    title = safety.mask(_clean(clip["title"] or source["title"] or hook, banned))
    kind = "compilation" if feats.get("format") == "compilation" else (feats.get("type") or "other")
    emoji = TYPE_EMOJI.get(kind, "🔥")
    series = feats.get("series") or {}
    max_tags = int(ctx.cfg.get("metadata", {}).get("max_hashtags", 5))
    tags = hashtags(prof, acc["id"], f"{render_id}", specific=feats.get("ig_tags"), max_tags=max_tags)
    if ed.get("hashtags"):  # owner's own hashtags
        tags = list(ed["hashtags"])[:max_tags]
    recent = [r[0] or "" for r in ctx.db.execute(
        "SELECT caption FROM renders WHERE account_id=? AND caption IS NOT NULL ORDER BY id DESC LIMIT 50",
        (acc["id"],))]
    rng = seeded(acc["id"], render_id)

    ai = (feats.get("ig_caption") or "").strip()
    if not ai and feats.get("v2"):
        ai = _llm_caption(ctx, hook, title, kind)
        if ai:  # remember it so re-renders / other accounts reuse it without another call
            feats["ig_caption"] = ai
            ctx.db.execute("UPDATE clips SET features=? WHERE id=?", (json.dumps(feats, ensure_ascii=False), clip["id"]))
    allowed = list(ctx.cfg.get("metadata", {}).get("allowed_handles") or []) + [str(acc.get("handle") or "")]
    ai = safety.clean_ai_text(safety.mask(_clean(ai, banned)), allowed)
    hook = safety.clean_ai_text(hook, allowed)
    title = safety.clean_ai_text(title, allowed)

    caption = ""
    from . import settings
    if feats.get("spoiler") and settings.spoiler_policy(ctx) == "label":
        hook = f"⚠️ SPOILER • {hook}"
    if ai:
        part = ""
        if series.get("part"):
            part = f"📺 Part {series['part']}" + (f"/{series['of']}" if series.get("of") else "")
        lines = [f"{hook} {emoji}".strip(), ai]
        if part:
            nxt = ("Next part kal 👉 follow karo taaki miss na ho" if series.get("of") and series["part"] < series["of"]
                   else "Pura series profile pe hai 👆")
            lines.insert(1, f"{part} • {nxt}")
        if ai.count("?") == 0:
            lines.append(rng.choice(QUESTIONS))
        lines.append(f"🎥 Credit: {channel}")
        if acc.get("cta"):
            lines.append(acc["cta"])
        body = "\n\n".join(x for x in lines if x)
        if live:
            body = f"🔴 LIVE NOW: {body}\n\nWatch live 👉 {source['url']}"
        caption = f"{body}\n\n{' '.join(tags)}"
    else:
        templates = list(prof.get("caption_templates") or DEFAULT_TEMPLATES)
        rng.shuffle(templates)
        for tpl in templates:
            body = tpl.format(hook=hook, title=title, channel=channel)
            if series.get("part") and f"Part {series['part']}" not in body:
                body = f"📺 Part {series['part']}\n\n{body}"
            if live:
                body = f"🔴 LIVE NOW: {body}\n\nWatch live 👉 {source['url']}"
            caption = f"{body}\n\n{' '.join(tags)}"
            if all(difflib.SequenceMatcher(None, caption, r).ratio() < 0.85 for r in recent):
                break
    if ed.get("caption"):  # owner wrote the caption: use it as written, keep the credit + tags
        own = safety.mask(ed["caption"]).strip()
        if "credit" not in own.lower() and channel.lower() not in own.lower():
            own += f"\n\n🎥 Credit: {channel}"
        caption = own if "#" in ed["caption"] else f"{own}\n\n{' '.join(tags)}"
    collabs = _collaborators(ctx, acc, prof, source)
    if acc["platform"] == "youtube":
        yt = safety.clean_ai_text(safety.mask(feats.get("yt_title") or ""), allowed)
        if ed.get("yt_title"):
            yt = safety.mask(ed["yt_title"])
        yt_title = yt if "#shorts" in (yt or "").lower() else f"{(yt or hook or title)[:85].rstrip()} #Shorts"
        if ed.get("caption"):
            ai = safety.mask(ed["caption"]).strip()
        desc = (f"{hook}\n\n{ai or title}\n\n🎥 Original: {channel} "
                f"{source['url'] if (source['url'] or '').startswith('http') else ''}\n"
                f"{acc.get('cta', 'Subscribe for daily clips!')}\n\n{' '.join(tags[:3])}\n\n"
                "Clip shared with credit to the original creator.")
        return {"title": yt_title[:100], "caption": desc, "description": desc, "hashtags": " ".join(tags),
                "collaborators": []}
    return {"title": title[:100], "caption": caption[:2200], "description": None, "hashtags": " ".join(tags),
            "collaborators": collabs}


def _collaborators(ctx, acc: dict, prof: dict, source) -> list[str]:
    """Instagram collab invites (max 3): account-wide `collaborators:` plus per-channel ones from the profile's
    allowed_channels entry (`ig_collab: their_username`). The creator must accept once per reel in the IG app."""
    if acc.get("platform") != "instagram":
        return []
    out = [str(u) for u in (acc.get("collaborators") or [])]
    for ch in prof.get("allowed_channels") or []:
        if isinstance(ch, dict) and ch.get("ig_collab") and (
                ch.get("channel_id") == source["channel_id"] or (ch.get("name") or "").lower() ==
                (source["channel_name"] or "").lower()):
            out.append(str(ch["ig_collab"]))
    seen, res = set(), []
    for u in out:
        u = u.strip().lstrip("@")
        if u and u.lower() not in seen:
            seen.add(u.lower())
            res.append(u)
    return res[:3]
