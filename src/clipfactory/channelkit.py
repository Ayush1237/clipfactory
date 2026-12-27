"""Channel setup kit (/channel): everything a new YouTube + Instagram page needs, made by ClipFactory.

Made here: 5 channel names + handles, tagline, About text, keywords, 3 profile pictures (original designs, no game
logos), 2 banners, a watermark, Instagram name + bio.
Applied by ClipFactory through the API: About text, keywords, country, language, banner, watermark, playlists.
Done by you (YouTube/Instagram don't let apps change them): creating the channel, its name, @handle, profile
picture, links and contact email. The bot sends those as copy-ready text and images with the exact taps.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import db, safety

FALLBACK = {
    "names": ["Vice City Vibes", "Leonida Hub", "Gamer Adda", "Mission Masala", "Open World Desi"],
    "handles": ["vicecityvibes.in", "leonidahub", "gameradda.live", "missionmasala", "openworlddesi"],
    "tagline": "Daily GTA 6 moments in Hinglish",
    "keywords": ["gta 6", "gta 6 hindi", "gta 6 gameplay", "gta 6 funny moments", "gta 6 hidden cars",
                 "gta 6 tips", "gta 6 missions", "techno gamerz gta 6", "gta 6 india", "gaming shorts hindi"],
}
ABOUT = ("🎮 Roz GTA 6 ke best moments: funny fails, crazy chases, missions aur story, Hinglish mein.\n"
         "📺 Daily Shorts + har hafte Top 5 lists aur guides (hidden cars, secret places, mission tips).\n"
         "🙏 Clips creators ki permission se, poore credit ke saath. Full streams ke links description mein.\n"
         "🔔 Subscribe karo aur comment mein batao agla video kis pe chahiye!\n\n"
         "Business: {email}")


def folder(ctx) -> Path:
    p = ctx.data / "channel"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load(ctx) -> dict:
    return json.loads(db.kv_get(ctx.db, "chkit") or "{}")


def save(ctx, kit: dict) -> dict:
    db.kv_set(ctx.db, "chkit", json.dumps(kit, ensure_ascii=False))
    return kit


def _email(ctx) -> str:
    return str(ctx.cfg.get("branding", {}).get("business_email") or "arjunasculture@gmail.com")


def ideas(ctx, hint: str = "") -> dict:
    """Names, handles, tagline, About, keywords, Instagram name + bio (Gemini, or a solid fallback)."""
    from .v2.gemini import Gemini
    gem = Gemini(ctx)
    res = None
    if gem.available("gemini_text"):
        prompt = ("Create branding for a NEW Indian gaming channel (YouTube + Instagram). It posts daily Hinglish GTA 6 "
                  "clips (funny moments, chases, missions, story), weekly Top 5 lists and guides, using footage from "
                  "creators with permission and full credit. Must not look official or impersonate Rockstar/GTA "
                  "(no 'Official', no Rockstar) and must not copy an existing big channel's name.\n"
                  f"Owner's wishes: {str(hint)[:200] or 'none'}\n"
                  "Return JSON only: {\"names\":[5 catchy names, max 22 characters],"
                  "\"handles\":[5 matching handles: lowercase letters, digits, dot, underscore; 3-30 characters; no @],"
                  "\"tagline\":\"max 40 characters\","
                  "\"about\":\"YouTube About text, 500-850 characters, Hinglish with emoji lines: what viewers get, "
                  "upload schedule (daily Shorts, weekly long videos), a credit line, a call to subscribe, and a last "
                  f"line exactly: Business: {_email(ctx)}\","
                  "\"keywords\":[12 search keywords],\"ig_name\":\"Instagram name field, max 30 characters\","
                  "\"ig_bio\":\"Instagram bio, max 150 characters, no links\"}")
        try:
            res = gem.text_json(prompt, service="gemini_text", temperature=0.9)
        except Exception as e:
            ctx.log.info("channel ideas via Gemini failed: %s", e)
    res = res or {}
    clean = lambda t, n: safety.clean_ai_text(safety.mask(" ".join(str(t or "").split())))[:n].strip()  # noqa: E731
    names = [clean(n, 30) for n in (res.get("names") or []) if clean(n, 30)][:5] or FALLBACK["names"]
    handles = [re.sub(r"[^a-z0-9._]", "", str(h).lower().lstrip("@"))[:30] for h in (res.get("handles") or [])]
    handles = [h for h in handles if len(h) >= 3][:5] or FALLBACK["handles"]
    about = safety.mask(str(res.get("about") or "")).strip()[:1000]
    if len(about) < 200:
        about = ABOUT.format(email=_email(ctx))
    if _email(ctx) not in about:
        about = about[:1000 - 40].rstrip() + f"\n\nBusiness: {_email(ctx)}"
    return {"names": names, "handles": handles, "tagline": clean(res.get("tagline"), 40) or FALLBACK["tagline"],
            "about": about, "keywords": [clean(k, 40).lower() for k in (res.get("keywords") or [])][:15]
            or FALLBACK["keywords"],
            "ig_name": clean(res.get("ig_name"), 30), "ig_bio": clean(res.get("ig_bio"), 150)}


def initials(name: str) -> str:
    words = [w for w in re.split(r"[\s_.\-]+", name) if w and w[0].isalnum()]
    return ("".join(w[0] for w in words[:2]) or name[:2]).upper()


def avatars(ctx, name: str) -> list[Path]:
    """3 original profile pictures (everything important inside the centre circle YouTube shows)."""
    from PIL import Image, ImageDraw, ImageFilter
    from .render import covers
    S, ini, out = 800, initials(name), []
    font = covers.find_font()

    def text_center(img, txt, size, fill, stroke=0, stroke_fill=(0, 0, 0), y=400):
        d = ImageDraw.Draw(img)
        d.text((S // 2, y), txt, font=covers._font(font, size), fill=fill, anchor="mm",
               stroke_width=stroke, stroke_fill=stroke_fill)

    # 1. neon ring
    a = Image.new("RGB", (S, S), (14, 8, 30))
    d = ImageDraw.Draw(a)
    for r, c in ((360, (255, 0, 170)), (340, (0, 220, 255))):
        d.ellipse([S // 2 - r, S // 2 - r, S // 2 + r, S // 2 + r], outline=c, width=22)
    glow = Image.new("RGB", (S, S))
    text_center(glow, ini, 330, (0, 220, 255))
    a = Image.blend(a, glow.filter(ImageFilter.GaussianBlur(18)), 0.45)
    text_center(a, ini, 330, (255, 255, 255))
    # 2. bold split
    b = Image.new("RGB", (S, S), (12, 12, 12))
    ImageDraw.Draw(b).polygon([(0, 0), (S, 0), (0, S)], fill=(255, 212, 0))
    text_center(b, ini, 340, (255, 255, 255), stroke=16)
    text_center(b, "GAMING", 70, (255, 212, 0), stroke=6, y=640)
    # 3. badge
    c = Image.new("RGB", (S, S))
    dc = ImageDraw.Draw(c)
    for y in range(S):  # vertical red -> orange gradient
        dc.line([(0, y), (S, y)], fill=(230, 40 + y * 120 // S, 40))
    dc.ellipse([110, 110, 690, 690], fill=(255, 255, 255))
    dc.rounded_rectangle([300, 210, 500, 290], radius=36, fill=(230, 60, 40))  # little controller
    dc.ellipse([330, 235, 360, 265], fill=(255, 255, 255))
    dc.ellipse([440, 235, 470, 265], fill=(255, 255, 255))
    text_center(c, ini, 260, (230, 60, 40), y=450)
    for k, img in enumerate((a, b, c), 1):
        p = folder(ctx) / f"avatar_{k}.png"
        img.save(p)
        out.append(p)
    return out


def banners(ctx, name: str, tagline: str) -> list[Path]:
    """2 banners (2560x1440, text inside YouTube's safe area)."""
    from PIL import Image, ImageDraw
    from .render import covers
    frames = sorted((ctx.data / "previews").glob("frame_*.jpg"), key=lambda p: p.stat().st_mtime, reverse=True)[:3]
    out = [covers.make_banner(frames, name, tagline, folder(ctx) / "banner_1.jpg")]
    img = Image.new("RGB", (2560, 1440), (10, 8, 24))
    d = ImageDraw.Draw(img)
    for i in range(-1440, 2560, 160):  # neon diagonal stripes
        d.line([(i, 1440), (i + 1440, 0)], fill=(40, 20, 80), width=60)
    font = covers.find_font()
    covers._text(d, (1280, 540), name.upper(), covers._font(font, 140), (255, 255, 255), stroke=8, anchor="ma")
    covers._text(d, (1280, 720), tagline, covers._font(font, 58), (0, 220, 255), stroke=4, anchor="ma")
    covers._text(d, (1280, 820), "NEW VIDEOS DAILY", covers._font(font, 44), (255, 212, 0), stroke=3, anchor="ma")
    p = folder(ctx) / "banner_2.jpg"
    img.save(p, quality=92)
    out.append(p)
    return out


def make_assets(ctx, kit: dict) -> dict:
    kit["avatars"] = [str(p) for p in avatars(ctx, kit["name"])]
    kit["banners"] = [str(p) for p in banners(ctx, kit["name"], kit.get("tagline") or "")]
    return save(ctx, kit)


# ------------------------------------------------------------------------------------------------ YouTube
def yt_account(ctx) -> dict | None:
    from .longvideo import yt_account as _a
    return _a(ctx)


def channel_info(ctx, acc: dict) -> dict | None:
    """The connected account's channel, or None when the Google account has no channel yet."""
    from .services.youtube import YTChannel
    items = YTChannel(ctx, acc).yt.channels().list(part="snippet,brandingSettings", mine=True).execute().get("items")
    return items[0] if items else None


def apply(ctx, acc: dict, kit: dict) -> list[str]:
    """Everything the API allows. Each step reports ✅ or ⚠️ on its own (one failure never stops the rest)."""
    from .services.youtube import YTChannel
    yc = YTChannel(ctx, acc)
    report = []

    def step(label, fn):
        try:
            fn()
            report.append(f"✅ {label}")
        except Exception as e:
            report.append(f"⚠️ {label}: {str(e)[:140]}")
    step("About text + keywords + country India + language Hindi",
         lambda: yc.update_channel_basics(kit["about"], " ".join(f'"{k}"' if " " in k else k for k in kit["keywords"]),
                                          country="IN", language="hi"))
    if kit.get("banners"):
        step("Banner", lambda: yc.set_banner(Path(kit["banners"][int(kit.get("pick_banner") or 0)])))
    if kit.get("avatars"):
        step("Watermark on videos (your logo, bottom right)",
             lambda: yc.set_watermark(_watermark(ctx, Path(kit["avatars"][int(kit.get("pick_avatar") or 0)]))))
    for title in ("GTA 6 Shorts", "Top 5 & Guides", "Best Moments"):
        step(f"Playlist: {title}", lambda t=title: yc.ensure_playlist(t))
    kit["applied"] = True
    save(ctx, kit)
    return report


def _watermark(ctx, avatar: Path) -> Path:
    from PIL import Image
    p = folder(ctx) / "watermark.png"
    Image.open(avatar).convert("RGB").resize((150, 150)).save(p)
    return p


def manual_steps(ctx, kit: dict, has_channel: bool) -> str:
    h = kit.get("handle") or (kit.get("handles") or ["yourhandle"])[0]
    lines = ["📱 Only you can do these (YouTube doesn't let apps change them):", ""]
    if not has_channel:
        lines += ["1. Open m.youtube.com/create_channel (logged in as the channel's Gmail, e.g. mahsiya127).",
                  f"   Name:  {kit['name']}", f"   Handle:  {h}", "   Picture: save the profile picture I sent and pick it.",
                  "   Then tap ✅ Channel created below.", ""]
    else:
        lines += [f"1. Name / handle / picture: YouTube app → You → your channel → ✏️ → Name: {kit['name']} · Handle: "
                  f"{h} · picture: the one I sent.", ""]
    lines += ["2. Links (YouTube app → ✏️ → Links): your Instagram profile link.",
              f"3. Contact email (studio.youtube.com → Customisation → Basic info): {_email(ctx)}",
              "4. youtube.com/verify (free SMS): unlocks custom thumbnails.",
              "5. YouTube Studio → Settings → Upload defaults: Category Gaming, language Hindi (optional).", "",
              "📸 Instagram → Edit profile:", f"   Name: {kit.get('ig_name') or kit['name']}",
              f"   Bio: {kit.get('ig_bio') or kit.get('tagline', '')}", "   Picture: the same profile picture."]
    return "\n".join(lines)
