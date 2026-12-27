"""Telegram control bot: the whole ClipFactory from your phone (long polling, owner-only, runs inside the daemon).

How it feels to use:
- Type "/" and Telegram lists every command with what it does (setMyCommands).
- A button panel stays under the typing box: Add video, Status, Queue, Approvals, Settings, Menu.
- Paste any YouTube link (also "make 5 reels <link>" or a live link) and it's queued: no commands needed.
- Menus update in place (no chat spam); approval cards lose their buttons once you decide.
- Risky actions ask "Sure?" first. Long jobs (health check, fixes) run in the background and report back.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from . import actions, approvals, db, settings
from .models import RIGHTS_BASIS
from .services import telegram
from .util import iso, parse_iso, utcnow

COMMANDS = [
    ("menu", "🏠 Main menu with buttons"),
    ("add", "📥 Make reels from a YouTube link (or just paste the link)"),
    ("find", "🔎 Search YouTube: /find techno gamerz gta 6 live"),
    ("status", "📊 What ClipFactory is doing right now"),
    ("queue", "📅 Next posts: preview, skip or post now"),
    ("pending", "✅ Reels waiting for your OK"),
    ("videos", "🎬 Your videos and the reels made from each"),
    ("postnow", "⚡ Post the next reel right now"),
    ("pause", "⏸ Stop posting (nothing is lost)"),
    ("resume", "▶️ Start posting again"),
    ("settings", "⚙️ Approval, reels per day, style, warm-up, beep"),
    ("live", "🔴 Clip a stream while it is live: /live <link>"),
    ("watch", "👀 Auto-make reels from a channel: /watch <channel link>"),
    ("watching", "📺 Channels I watch automatically"),
    ("health", "🩺 Check everything, fix problems"),
    ("errors", "🧯 Last problems, with retry"),
    ("retry", "🔁 Retry failed posts and edits"),
    ("report", "📈 Views and best reels"),
    ("hooks", "🪝 Hook ideas · /hooks add <a hook you liked>"),
    ("logs", "📜 Last log lines"),
    ("restart", "♻️ Restart ClipFactory on the laptop"),
    ("edit", "🛠 Edit a reel: /edit 12 (or tap 🛠 on any reel)"),
    ("wishlist", "📝 Edits I can't do yet (go into the next update)"),
    ("music", "🎵 Music: Instagram songs, your BGM library, memes, polls"),
    ("long", "🎬 5-6 min YouTube video: /long top 5 hidden cars"),
    ("info", "📸 Info post: slides + caption + music reel (/info secret cars, or a video link)"),
    ("gemini", "🤖 Gemini meter: today's free limit, used and left"),
    ("youtube", "▶️ Connect YouTube from the phone"),
    ("channel", "🎨 Channel setup: name, logo, banner, About, keywords"),
    ("setup", "✅ Setup checklist: what's left to do"),
    ("scorecard", "📈 This week vs last week"),
    ("creators", "🤝 Creators and permission proof"),
    ("voice", "🎙 Your voice lines (send a voice note to add one)"),
    ("words", "🔤 Game names for captions: /words add Lucia"),
    ("mediakit", "🧾 Media kit image for brands"),
    ("bio", "✍️ 3 Instagram bio ideas"),
    ("setpin", "🔒 PIN for risky actions: /setpin 1234"),
    ("cancel", "✖️ Cancel what I asked you to type"),
    ("help", "❓ How to use this bot"),
]

KEYBOARD = [["📥 Add video", "📊 Status"], ["📅 Queue", "✅ Approvals"], ["⚙️ Settings", "🏠 Menu"]]
BUTTON_TEXT = {"📥 add video": "/add", "📊 status": "/status", "📅 queue": "/queue", "✅ approvals": "/pending",
               "⚙️ settings": "/settings", "🏠 menu": "/menu"}
WORDS = [  # plain words (no slash) that also work
    (("info post", "photo post", "image post", "carousel", "slides post", "slide post"), "/info"),
    (("gemini", "free limit", "quota"), "/gemini"),
    (("pause", "stop posting", "ruko", "band karo"), "/pause"), (("resume", "start posting", "chalu"), "/resume"),
    (("post now", "abhi post", "post next"), "/postnow"), (("status", "kya chal", "update"), "/status"),
    (("queue", "schedule", "next post"), "/queue"), (("approve", "pending", "approval"), "/pending"),
    (("setting",), "/settings"), (("health", "problem", "error"), "/health"), (("help", "kaise"), "/help"),
    (("video", "make reel", "make video", "reel bana", "video bana"), "/add"), (("menu", "hi", "hello"), "/menu"),
]

INFO_RE = re.compile(r"(?i)\b(info post|photo post|image post|carousel|slides? post)\b")
FIND_RE = re.compile(r"(?i)^\s*(please\s+)?(find|search)\b|\b(dhundo|dhoondo|dhundho|khojo|search karo|find karo)\b")

HELP = """❓ How to use ClipFactory from Telegram

📥 Make reels: paste a YouTube link here. That's it.
🔎 Don't have the link? Type "find techno gamerz gta 6 live" and tap 🎬 on the right result.
   • "5 reels <link>" makes at most 5
   • a live stream link gets recorded and clipped while it's live
   I message you when the reels are ready and when they're scheduled.

✅ Approving: if approval is on (⚙️ Settings), every reel comes here as a video with buttons:
   ✅ Post · ❌ Reject · ⚡ Post now · ✏️ Heading (type a new title) · 🎨 Colour (another colour look)
   The buttons disappear once you decide.

📅 Queue: see the next posts, preview them, skip one, or post one right now.
⚙️ Settings: approval on/off, auto-approve, reels per day, edit style, warm-up, beep, test mode.
⏸ Pause / ▶️ Resume: stop or start posting. Nothing gets lost.
🩺 Health: checks internet, keys, accounts and stuck items, and can fix them.
🎙 Send a voice note ("Bhai ye dekho!") and new reels start with your voice. That's what makes them "original".
📦 Updates: send me the ClipFactory_v….zip I give you; I install it myself.
✅ /setup shows what's still left for you to do.
🎬 /long top 5 hidden cars = a 5-6 minute YouTube video from footage I already found, in your voice.
📸 /info secret car locations = carousel slides + caption + music reel, ready for YOU to post (Instagram + YouTube).
   /info <YouTube link> uses real frames from that video. Cheats, characters, tips work too.
▶️ /youtube connects YouTube from the phone. 🎵 /music: Instagram songs, your BGM, memes, polls.
🛠 Edit any reel: tap 🛠 Edit, then tap buttons or just type / speak: "hook funny karo", "2 sec pehle se shuru karo",
"music hatao", "thumbnail badlo", or send your own cover photo.

Type / to see every command. The buttons under the typing box are the shortcuts.
Note: the bot answers while the laptop is on. Reels already uploaded to the cloud (☁️) still go out when it's off."""


class Bot:
    def __init__(self, make_ctx, run_group, kick=None):
        self.make_ctx, self.run_group = make_ctx, run_group
        self.kick_fn = kick
        self.offset = 0

    # ---------------------------------------------------------------- plumbing
    def reply(self, text, buttons=None, keyboard=False):
        return telegram.send(text, buttons, keyboard=telegram.reply_kb(KEYBOARD, "Paste a YouTube link…")
                             if keyboard else None)

    def show(self, view: tuple[str, list], mid: int | None = None):
        """Show a view: edit the menu message in place if we came from a button, else send a new one."""
        text, buttons = view
        if mid:
            res = telegram.edit(mid, text, buttons)
            if isinstance(res, dict) and (res.get("ok") or "not modified" in str(res.get("description", ""))):
                return res
        return telegram.send(text, buttons)

    def kick(self, group: str, profile: str | None = None):
        """Start a stage group now (through the scheduler when running as the daemon)."""
        if self.kick_fn:
            try:
                return self.kick_fn(group)
            except Exception:
                pass
        threading.Thread(target=self.run_group, args=(group, profile), daemon=True).start()

    def bg(self, fn, *args):
        """Run something slow in the background with its own database connection; report errors."""
        def work():
            c = self.make_ctx()
            try:
                fn(c, *args)
            except Exception as e:
                telegram.send(f"⚠️ {getattr(fn, '__name__', 'task')} failed: {str(e)[:300]}")
            finally:
                c.db.close()
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- text messages
    def handle(self, ctx, text: str) -> None:
        text = (text or "").strip()
        if not text:
            return
        low = text.lower()
        link = actions.parse_link(text)
        if text.startswith("/"):
            parts = text.split()
            cmd, args = parts[0].split("@")[0].lower(), parts[1:]
        elif low in BUTTON_TEXT:
            cmd, args = BUTTON_TEXT[low], []
        else:
            waiting = self._awaiting(ctx)
            if waiting and not link:
                return self._answer_prompt(ctx, waiting, text)
            if link and INFO_RE.search(text):  # "info post <link>": slides from that video, not reels
                return self.command(ctx, "/info", [], text)
            if link:
                return self.add_link(ctx, link, text)
            if FIND_RE.search(text):  # "find techno gamerz gta 6 live" / "techno gamerz ka gta video dhundo"
                return self.command(ctx, "/find", [], text)
            cmd = next((c for words, c in WORDS if any(w in low for w in words)), None)
            if not cmd:
                return self.reply("🙂 I didn't get that. Paste a YouTube link and I'll make reels from it, "
                                  "or use the buttons below.", keyboard=True)
            args = []
        self.command(ctx, cmd, args, text)

    def command(self, ctx, cmd: str, args: list[str], raw: str = "") -> None:
        if cmd == "/start":
            self.reply("👋 ClipFactory is connected. Paste a YouTube link any time to make reels.\n"
                       "Type / to see all commands.", keyboard=True)
            return self.show(view_home(ctx))
        if cmd in ("/menu",):
            return self.show(view_home(ctx))
        if cmd == "/help":
            return self.reply(HELP, keyboard=True)
        if cmd == "/cancel":
            db.kv_set(ctx.db, "await", "")
            return self.reply("OK, cancelled.")
        if cmd in ("/add", "/run", "/live"):
            link = actions.parse_link(raw)
            if link:
                if cmd == "/live":
                    link["live_hint"] = True
                return self.add_link(ctx, link, raw)
            if cmd == "/run" and args and args[0] in ctx.cfg.get("profiles", {}):
                self.kick("production", args[0])
                return self.reply(f"▶️ Running production for {args[0]} now")
            self._ask(ctx, "live" if cmd == "/live" else "link")
            return self.reply("📥 Send me the YouTube link" + (" of the live stream" if cmd == "/live" else "") +
                              " 👇\n(Tip: \"5 reels <link>\" makes at most 5.)")
        if cmd == "/find":
            q = " ".join(args) if text_is_cmd(raw) else _strip_find_words(raw)
            if not q:
                self._ask(ctx, "search")
                return self.reply("🔎 What should I search on YouTube? (e.g. techno gamerz gta 6 live)")
            return self.find(ctx, q)
        if cmd == "/edit":
            if args and args[0].lstrip("#").isdigit():
                rid = int(args[0].lstrip("#"))
                self._ask(ctx, "edit", rid)
                return self.show(view_edit(ctx, rid))
            return self.reply("Use /edit <reel number> (e.g. /edit 12), or tap 🛠 Edit on a reel.")
        if cmd == "/music":
            return self.show(view_music(ctx))
        if cmd == "/long":
            topic = " ".join(args).strip()
            return self.long_start(ctx, topic) if topic else self.show(view_long(ctx))
        if cmd == "/info":
            return self.info_cmd(ctx, args, raw)
        if cmd == "/gemini":
            from .v2.gemini import meter
            return self.reply(meter(ctx), [[("📊 Status", "v:status"), ("⚙️ Settings", "v:settings")]])
        if cmd == "/youtube":
            return self.youtube_connect(ctx)
        if cmd == "/channel":
            return self.channel_start(ctx, " ".join(args))
        if cmd == "/wishlist":
            from . import edits
            items = edits.wishlist(ctx)[-15:]
            return self.reply("📝 Edits you asked for that I can't do yet (I'll add them in an update):\n" +
                              "\n".join(f"• {i['what']}" + (f" (#{i['rid']})" if i.get("rid") else "") for i in items)
                              if items else "📝 Wishlist is empty: everything you asked for so far was possible.")
        if cmd == "/setup":
            return self.show(view_setup(ctx))
        if cmd == "/scorecard":
            from . import growth
            return self.reply(growth.scorecard(ctx), [[("🧾 Media kit", "do:mediakit")]])
        if cmd == "/creators":
            return self.show(view_creators(ctx))
        if cmd == "/voice":
            return self.show(view_voice(ctx))
        if cmd == "/words":
            return self.reply(words_cmd(ctx, args))
        if cmd == "/mediakit":
            return self.mediakit(ctx)
        if cmd == "/bio":
            return self.bio(ctx)
        if cmd == "/setpin":
            from . import settings as st_
            if st_.pin_set(ctx) and (len(args) < 2 or not st_.pin_ok(ctx, args[0])):
                return self.reply("A PIN is already set. Use: /setpin <old PIN> <new PIN>")
            new = args[-1] if args else ""
            if not (new.isdigit() and 4 <= len(new) <= 8):
                return self.reply("Use /setpin 1234 (4-8 digits). Then delete your message from this chat.")
            st_.set_pin(ctx, new)
            return self.reply("🔒 PIN set. Risky actions (live mode, approve all, restart, auto-fix, remove creator, "
                              "update) now ask for it. Delete your PIN message from this chat.")
        if cmd == "/removepin":
            from . import settings as st_
            if args and st_.pin_ok(ctx, args[0]):
                st_.set_pin(ctx, None)
                return self.reply("PIN removed.")
            return self.reply("Use /removepin <your PIN>")
        if cmd == "/watch":
            link = raw.split(None, 1)[1].strip() if len(raw.split(None, 1)) > 1 else ""
            if not link:
                self._ask(ctx, "watch")
                return self.reply("👀 Send the channel link (or any video link from that channel).")
            return self.watch_channel(ctx, link)
        if cmd == "/watching":
            return self.show(view_watching(ctx))
        if cmd == "/status":
            return self.show(view_status(ctx))
        if cmd == "/queue":
            return self.show(view_queue(ctx))
        if cmd in ("/pending", "/approvals"):
            return self.show(view_pending(ctx))
        if cmd == "/videos":
            return self.show(view_videos(ctx))
        if cmd == "/settings":
            return self.show(view_settings(ctx))
        if cmd == "/postnow":
            return self.do_post_now(ctx, None)
        if cmd in ("/pause", "/resume"):
            return self.reply(set_paused(ctx, cmd == "/pause"), [[("🏠 Menu", "v:home")]])
        if cmd in ("/health", "/doctor"):
            return self.health(ctx)
        if cmd == "/errors":
            return self.reply(errors_text(ctx), [[("🔁 Retry everything", "do:retry"), ("🩺 Health", "v:health")]])
        if cmd == "/retry":
            return self.reply(retry_all(ctx))
        if cmd == "/report":
            from .stages.report import build
            return self.reply(build(ctx))
        if cmd == "/strategy":
            from .util import read_json
            st = read_json(ctx.data / "strategy.json", {}) or {}
            return self.reply(f"🧠 Strategy {st.get('week', '')}\n"
                              f"{st.get('report', 'No weekly strategy yet (needs ~10 posts with stats).')}"
                              f"\n\nHooks: {st.get('hook_advice', '-')}")
        if cmd == "/hooks":
            from . import hooks
            if args and args[0] == "add" and len(args) > 1:
                hooks.add_swipe(" ".join(args[1:]))
                return self.reply(f"✅ Added to your hook ideas ({len(hooks.swipe(10_000))}). The AI copies the style.")
            win = hooks.winners(ctx, 5)
            return self.reply("🪝 Hook ideas (latest):\n" + "\n".join(f"• {h}" for h in hooks.swipe(10)) +
                              ("\n\n🏆 Your best hooks:\n" + "\n".join(f"• {w}" for w in win) if win else "") +
                              "\n\nAdd one: /hooks add <hook you liked while scrolling>")
        if cmd == "/logs":
            p = ctx.data / "logs" / "clipfactory.log"
            lines = p.read_text(encoding="utf-8", errors="replace").splitlines() if p.exists() else ["no logs"]
            if args and args[0].startswith("err"):
                lines = [ln for ln in lines if " ERROR " in ln or " WARNING " in ln]
            lines = lines[-30:]
            return self.reply("\n".join(lines)[-3800:])
        if cmd == "/restart":
            return self.reply("♻️ Restart ClipFactory on the laptop?", [[("✅ Yes, restart", "y:restart"),
                                                                       ("✖️ No", "v:home")]])
        # older commands keep working
        if cmd == "/approve" and args and args[0] in ("on", "off"):
            db.kv_set(ctx.db, "approval_mode", args[0])
            return self.reply(f"Approval {'ON: every reel comes here first' if args[0] == 'on' else 'OFF'}")
        if cmd == "/approveall":
            return self.reply(f"✅ Approved {actions.approve_all(ctx)} reels")
        if cmd == "/autoapprove" and args:
            a = args[0].lower()
            if a == "off" or a.replace(".", "", 1).isdigit():
                db.kv_set(ctx.db, "auto_approve_hours", "0" if a == "off" else a)
                return self.reply("Auto-approve off" if a == "off" else
                                  f"Auto-approve on: reels scoring 8+ post after {a}h without your tap")
        if cmd == "/warmup" and args and args[0] in ("on", "off"):
            db.kv_set(ctx.db, "warmup", args[0])
            return self.reply(f"Warm-up ramp {args[0]}")
        if cmd == "/skip" and args and args[0].isdigit():
            return self.reply(actions.skip_post(ctx, int(args[0])))
        if cmd == "/profiles":
            return self.reply(f"Active: {', '.join(ctx.profile_names())}\nAll: {', '.join(ctx.cfg['profiles'])}")
        if cmd == "/profile" and len(args) == 2 and args[1] in ctx.cfg["profiles"]:
            act = set(ctx.profile_names())
            act.add(args[1]) if args[0] == "on" else act.discard(args[1])
            db.kv_set(ctx.db, "active_profiles", ",".join(sorted(act)))
            return self.reply(f"Active profiles: {', '.join(sorted(act)) or 'none'}")
        self.reply("🤔 Unknown command. Type / to see the list, or tap 🏠 Menu.", keyboard=True)

    # ---------------------------------------------------------------- prompts ("send me the new heading")
    def _ask(self, ctx, kind: str, rid=None, extra: dict | None = None):
        db.kv_set(ctx.db, "await", json.dumps({"kind": kind, "rid": rid, "t": time.time(), **(extra or {})}))

    def _awaiting(self, ctx) -> dict | None:
        w = json.loads(db.kv_get(ctx.db, "await") or "{}") if db.kv_get(ctx.db, "await") else {}
        return w if w and time.time() - float(w.get("t", 0)) < 900 else None

    def _answer_prompt(self, ctx, w: dict, text: str):
        db.kv_set(ctx.db, "await", "")
        if w["kind"] == "pin":
            from . import settings as st_
            if st_.pin_ok(ctx, text):
                self.confirmed(ctx, w["action"], w.get("mid"), checked=True)
                return self.reply("🔓 OK. (Delete your PIN message from this chat.)")
            return self.reply("❌ Wrong PIN. Nothing was done.")
        if w["kind"] == "creply":
            from . import growth
            return self.reply(growth.send_reply(ctx, str(w["rid"]), text))
        if w["kind"] == "proof":
            return self.reply("Send the screenshot as a photo (not text). /cancel to stop.")
        if w["kind"] == "search":
            return self.find(ctx, text)
        if w["kind"] == "watch":
            return self.watch_channel(ctx, text)
        if w["kind"] == "heading":
            msg = actions.rerender(ctx, int(w["rid"]), hook=text)
            self.kick("production")
            return self.reply(msg)
        if w["kind"] == "edit":
            return self.edit_words(ctx, int(w["rid"]), text)
        if w["kind"] in ("ecap", "etags", "eytt"):
            from . import edits
            op = {"ecap": {"op": "caption", "text": text}, "etags": {"op": "hashtags", "text": text},
                  "eytt": {"op": "yt_title", "text": text}}[w["kind"]]
            return self.reply(edits.apply(ctx, int(w["rid"]), [op]), [[("🛠 Edit menu", f"ed:{w['rid']}")]])
        if w["kind"] == "cover_photo":
            return self.reply("Send the cover as a photo (not text). /cancel to stop.")
        if w["kind"] == "chname":
            from . import channelkit
            kit = channelkit.load(ctx)
            kit["name"] = safety_name(text)
            channelkit.save(ctx, kit)
            return self._channel_assets(ctx)
        if w["kind"] == "song":
            return self.song_search(ctx, int(w["rid"]), text.strip()[:60])
        if w["kind"] == "ipedit":
            return self.info_change(ctx, int(w["rid"]), text)
        if w["kind"] == "epoll":
            from . import edits
            op = {"op": "poll", "value": "off"} if text.strip().lower() == "off" else {"op": "poll", "options": text}
            return self.reply(edits.apply(ctx, int(w["rid"]), [op]), [[("🛠 Edit menu", f"ed:{w['rid']}")]])
        return self.reply("That doesn't look like a YouTube link. Send the link (youtube.com or youtu.be).")

    # ---------------------------------------------------------------- links
    def add_link(self, ctx, link: dict, raw: str = ""):
        db.kv_set(ctx.db, "await", "")
        rights = settings.default_rights(ctx)
        res = self.reply("🔎 Checking the video…")
        mid = telegram.msg_id(res)
        if not rights:  # first link ever: ask once who owns the content, remembered after that
            db.kv_set(ctx.db, f"pending_link:{link['video_id']}", json.dumps(link))
            rows = [[(label, f"rt:{k}:{link['video_id']}")] for k, label in actions.RIGHTS_LABEL.items()]
            return self.show(("One-time question: whose content is this?\n(I'll remember your answer; change it "
                              "later in ⚙️ Settings.)", rows), mid)
        self.bg(self._queue_link, link, rights, mid)

    def _queue_link(self, ctx, link: dict, rights: str, mid: int | None):
        info = actions.probe(link["url"])
        kind, msg = actions.add_video(ctx, link, rights, info=info)
        sid = None
        row = ctx.db.execute("SELECT id FROM sources WHERE video_id=?", (link["video_id"],)).fetchone()
        if row:
            sid = row["id"]
        if kind == "queued":
            self.kick("production")
            buttons = [[("🎬 My videos", "v:videos"), ("🛑 Cancel", f"cf:stop:{sid}")]]
        elif kind == "live":
            self.kick("live")
            buttons = [[("📊 Status", "v:status")]]
        elif kind == "exists":
            buttons = [[("🔁 Find more", f"rs:{sid}"), ("🎬 My videos", "v:videos")]]
        else:
            buttons = None
        if info.get("error") and kind == "queued":
            msg += "\n(Couldn't read the title right now; it will show after the download.)"
        self.show((msg, buttons or []), mid)

    def find(self, ctx, q: str):
        db.kv_set(ctx.db, "await", "")
        res = self.reply(f"🔎 Searching YouTube for: {q}")
        mid = telegram.msg_id(res)

        def run(c):
            try:
                items = actions.search(q)
            except Exception as e:
                return self.show((f"⚠️ Search failed: {str(e)[:200]}", []), mid)
            if not items:
                return self.show((f"Nothing found for: {q}", []), mid)
            lines, b = [f"🔎 {q}"], []
            for i, it in enumerate(items, 1):
                tag = "🔴 LIVE" if it["live"] else (actions.fmt_dur(it["duration"]) if it["duration"] else "")
                lines.append(f"{i}. {actions.short(it['title'], 60)}\n   {it['channel']} · {tag} · "
                             f"{actions.fmt_views(it['views'])} views")
                row = [(f"🎬 {i}. Make reels", f"mk:{it['video_id']}"),
                       (f"▶️ {i}", f"https://youtu.be/{it['video_id']}")]
                if it.get("channel_id"):
                    row.append(("👀 Channel", f"wc:{it['channel_id']}"))
                b.append(row)
            self.show(("\n".join(lines), b), mid)
        self.bg(run)

    def watch_channel(self, ctx, link: str):
        db.kv_set(ctx.db, "await", "")
        rights = settings.default_rights(ctx) or "permission"
        res = self.reply("👀 Looking up the channel…")
        mid = telegram.msg_id(res)

        def run(c):
            from .stages import channels
            ch, vids = channels.add(c, link, rights, settings.default_profile(c))
            if not ch:
                return self.show(("Couldn't find that channel. Send its link (youtube.com/@name) or a video link.",
                                  []), mid)
            latest = next((v for v in vids if v["tab"] == "streams" and not v["upcoming"]), None) or \
                (vids[0] if vids else None)
            b = [[("📺 Watching list", "v:watching")]]
            if latest:
                b.insert(0, [(f"🎬 Also clip the latest: {actions.short(latest['title'], 30)}", f"mk:{latest['id']}")])
            self.show((f"👀 Watching {ch['name']}.\nNew videos and stream replays get reels automatically, and live "
                       f"streams are recorded and clipped while live.\n(Content rights: {rights}. Change in ⚙️ "
                       "Settings.)", b), mid)
        self.bg(run)

    def on_voice(self, ctx, file_id: str):
        w = self._awaiting(ctx)
        if w and w.get("kind") == "edit":  # in the edit menu a voice note is an instruction, not a voice line
            db.kv_set(ctx.db, "await", "")
            return self.edit_voice(ctx, int(w["rid"]), file_id)
        if w and w.get("kind") == "lvoice":  # narration for a long YouTube video
            return self.long_voice(ctx, int(w["job"]), file_id)
        if w and w.get("kind") == "ipedit":  # spoken change for an info post
            db.kv_set(ctx.db, "await", "")
            return self.info_voice(ctx, int(w["rid"]), file_id)
        from . import voicelines
        tmp = voicelines.folder(ctx) / "incoming.ogg"
        if not telegram.download(file_id, tmp):
            return self.reply("Couldn't download the voice note. Try again.")
        try:
            out = voicelines.save(ctx, tmp)
        except Exception as e:
            return self.reply(f"⚠️ {str(e)[:200]}")
        finally:
            tmp.unlink(missing_ok=True)
        n = len(voicelines.listed(ctx))
        self.reply(f"🎙 Saved as voice line #{n} ({out.name}). New reels start with your voice (rotating between "
                   f"your {n} line(s)). Tip: short and hype, 1-3 seconds.", [[("🎙 My voice lines", "v:voice")]])

    def on_audio(self, ctx, file_id: str, name: str, size: int = 0):
        """A music file: ask which mood it is (or whether it's a voice line)."""
        from . import music
        if size > 20 * 1024 * 1024:
            return self.reply("That file is over 20 MB (Telegram bots can't download it). Send a shorter mp3.")
        db.kv_set(ctx.db, "pending_audio", json.dumps({"file_id": file_id, "name": name}))
        rows = [[(music.MOOD_LABEL[m], f"mz:{m}") for m in music.MOODS[:3]],
                [(music.MOOD_LABEL[m], f"mz:{m}") for m in music.MOODS[3:]] + [("🎙 My voice line", "mz:voice")]]
        self.reply(f"🎵 Got \"{name}\". Which mood is it? (Only send music you're allowed to use: YouTube Audio "
                   "Library, Pixabay, your own...)", rows)

    def on_document(self, ctx, doc: dict):
        from . import selfupdate
        name = str(doc.get("file_name") or "").lower()
        jsonish = name.endswith(".json") or "json" in str(doc.get("mime_type") or "").lower()
        small = int(doc.get("file_size") or 0) < 50_000 and not name.endswith(".zip")
        if jsonish or small:  # the Google client file (Telegram sometimes renames it to just a number)
            from . import ytconnect
            tmp = ctx.data / "tmp_client.json"
            if not telegram.download(doc["file_id"], tmp):
                return self.reply("Couldn't download the file. Try again.")
            try:
                why = ytconnect.save_client(ctx, tmp.read_bytes())
            finally:
                tmp.unlink(missing_ok=True)
            if not why:
                return self.reply("🔐 Google client saved (in secrets, never shown). Now tap Connect.",
                                  [[("▶️ Connect YouTube", "do:ytconnect")]])
            if jsonish:
                return self.reply(why)
        why = selfupdate.accept(doc.get("file_name", ""), int(doc.get("file_size") or 0))
        if why:
            return self.reply(why)
        out = ctx.data / "updates" / doc["file_name"]
        if not telegram.download(doc["file_id"], out):
            return self.reply("Couldn't download the file. Try again.")
        self.reply(f"📦 Got {doc['file_name']}. Install it now? ClipFactory restarts (about 5 min) and tells you the "
                   "result. If anything fails it goes back to the current version.",
                   [[("✅ Install", f"cf:update:{doc['file_name']}"), ("✖️ Not now", "v:home")]])

    def on_photo(self, ctx, file_id: str):
        w = self._awaiting(ctx)
        if w and w.get("kind") in ("cover_photo", "edit"):
            return self.cover_photo(ctx, int(w["rid"]), file_id)
        if not w or w.get("kind") != "proof":
            return self.reply("Nice picture 🙂 To use it as a reel cover, open 🛠 Edit on that reel first. For a "
                              "creator's permission screenshot, open 🤝 /creators first.")
        db.kv_set(ctx.db, "await", "")
        tmp = ctx.data / "proofs" / "incoming.jpg"
        if not telegram.download(file_id, tmp):
            return self.reply("Couldn't download the photo. Try again.")
        from . import creators
        creators.add_proof(ctx, w["cid"], w.get("name") or w["cid"], tmp)
        tmp.unlink(missing_ok=True)
        self.show(view_creators(ctx))

    # ---------------------------------------------------------------- owner edits (🛠)
    def _do_edit(self, c, rid: int, text: str) -> None:
        """Words -> edit operations -> applied (runs in the background)."""
        from . import edits
        res = edits.parse(c, rid, text)
        ops = res["ops"]
        if not ops:
            telegram.send("🤔 Samajh nahi aaya kya badalna hai. Jaise: \"hook funny karo\", \"2 sec pehle se shuru "
                          "karo\", \"music hatao\", \"thumbnail badlo\". Ya buttons use karo.",
                          [[("🛠 Edit menu", f"ed:{rid}")]])
            return
        asks = [o["op"] for o in ops if o.get("op") in edits.ASK_OPS]
        rest = [o for o in ops if o.get("op") not in edits.ASK_OPS]
        msg = edits.apply(c, rid, rest) if rest else ""
        if any(o.get("op") in edits.VIDEO_OPS for o in rest):
            self.kick("production")
        head = res.get("reply") or ("" if res.get("ai") else "(Gemini busy: understood with simple rules)")
        out = "\n".join(x for x in (head, msg) if x)
        if out:
            telegram.send(out)
        if "song" in asks:
            q = next((o.get("query") for o in ops if o.get("op") == "song"), "") or None
            self.song_search(c, rid, q)
        if "cover_pick" in asks:
            self._cover_sheet(c, rid)
        if "cover_photo" in asks:
            self._ask(c, "cover_photo", rid)
            telegram.send("📷 Send the cover picture as a photo.")

    def edit_words(self, ctx, rid: int, text: str):
        self.reply("🛠 Samajh raha hoon…")
        self.bg(lambda c: self._do_edit(c, rid, text))

    def edit_voice(self, ctx, rid: int, file_id: str):
        self.reply("🎧 Sun raha hoon…")

        def run(c):
            from . import edits
            tmp = c.data / "voice" / f"cmd_{rid}.ogg"
            if not telegram.download(file_id, tmp):
                telegram.send("Couldn't download the voice note. Try again.")
                return
            try:
                text = edits.transcribe_voice(c, tmp)
            finally:
                tmp.unlink(missing_ok=True)
            if not text:
                telegram.send("🎧 Kuch sunai nahi diya. Dobara bolo ya likh do.", [[("🛠 Edit menu", f"ed:{rid}")]])
                return
            telegram.send(f"🗣 \"{text[:300]}\"")
            self._do_edit(c, rid, text)
        self.bg(run)

    def _cover_sheet(self, c, rid: int):
        from . import edits
        res = edits.frame_sheet(c, rid)
        if not res:
            telegram.send(f"Video for #{rid} is not on the laptop any more.")
            return
        sheet, times = res
        telegram.send_photo(sheet, "🖼 Which frame for the cover? Tap its number. Or send your own picture.",
                            buttons=[[(str(i + 1), f"ck:{rid}:{i}") for i in range(len(times))],
                                     [("📷 My own picture", f"cp:{rid}")]])

    def cover_picker(self, ctx, rid: int):
        self.reply("🖼 Making 4 cover choices…")
        self.bg(lambda c: self._cover_sheet(c, rid))

    def cover_photo(self, ctx, rid: int, file_id: str):
        db.kv_set(ctx.db, "await", "")
        from . import edits
        out = ctx.data / "covers_custom" / f"{rid}.jpg"
        if not telegram.download(file_id, out):
            return self.reply("Couldn't download the photo. Try again.")
        msg = edits.apply(ctx, rid, [{"op": "cover_image", "path": str(out)}])
        self.kick("production")
        self.reply("📷 Your picture is the cover now. " + msg)

    def hook_ideas(self, ctx, rid: int):
        self.reply("💡 Writing 3 hooks…")

        def run(c):
            from . import edits
            ideas = edits.hook_ideas(c, rid)
            if not ideas:
                telegram.send("Gemini is busy right now. Write your own heading:", [[("✏️ My heading", f"hd:{rid}")]])
                return
            db.kv_set(c.db, f"hookideas:{rid}", json.dumps(ideas))
            telegram.send("💡 Pick a heading for #%d:\n\n" % rid + "\n".join(f"{i}. {h}" for i, h in enumerate(ideas, 1)),
                          [[(str(i), f"hk:{rid}:{i - 1}") for i in range(1, len(ideas) + 1)],
                           [("🔁 3 more", f"hi:{rid}"), ("✏️ Write my own", f"hd:{rid}")]])
        self.bg(run)

    def song_search(self, ctx, rid: int, query: str | None):
        self.reply("🎶 Searching Instagram's music…")

        def run(c):
            from . import music
            r = c.db.execute("SELECT account_id FROM renders WHERE id=?", (rid,)).fetchone()
            acc = next((a for a in c.cfg.get("accounts", []) if r and a["id"] == r["account_id"]), None)
            if not acc or acc.get("platform") != "instagram":
                telegram.send("Instagram songs only work on Instagram reels. YouTube uses your BGM library (/music).")
                return
            songs = music.ig_songs(c, acc, query)
            if not songs:
                telegram.send("No songs found (or Instagram's music isn't available on this connection). Try another "
                              "word, or use your own BGM (/music).", [[("🎶 Try again", f"sg:{rid}")]])
                return
            db.kv_set(c.db, f"songs:{rid}", json.dumps(songs[:6]))
            lines = [f"🎶 {'Trending' if not query else query} on Instagram: tap one for #{rid}"]
            lines += [f"{i}. {s['title']} · {s['artist']}" for i, s in enumerate(songs[:6], 1)]
            telegram.send("\n".join(lines), [[(str(i), f"sp:{rid}:{i - 1}") for i in range(1, min(6, len(songs)) + 1)],
                                             [("🔁 Other search", f"sg:{rid}"), ("🚫 No song", f"sn:{rid}")]])
        self.bg(run)

    # ---------------------------------------------------------------- 🎬 long YouTube videos
    def long_start(self, ctx, topic: str):
        from . import longvideo
        job = longvideo.new(ctx, topic)
        self.reply(f"🎬 Planning \"{job['topic']}\" from the footage I already have… (1-2 min)")

        def run(c):
            j = longvideo.load(c, job["id"])
            err = longvideo.plan(c, j)
            if err:
                j["status"] = "failed"
                longvideo.save(c, j)
                telegram.send(f"🎬 {err}", [[("💡 Other ideas", "v:long")]])
                return
            telegram.send(longvideo.script_text(j)[:3900] + "\n\nHow should I voice it?",
                          [[("🎙 My voice (best for YouTube money)", f"lv:{j['id']}:me")],
                           [("🤖 AI voice (faster)", f"lv:{j['id']}:ai")], [("❌ Cancel", f"lx:{j['id']}")]])
        self.bg(run)

    def _long_prompt(self, c, job: dict):
        from . import longvideo
        longvideo.prompt_part(c, job)

    def _long_build(self, c, job_id: int):
        from . import longvideo
        j = longvideo.load(c, job_id)
        if not j or j.get("status") == "cancelled":
            return
        telegram.send("🎬 All parts voiced. Building the video (downloading only the moments I use, HD)… "
                      "this takes a few minutes.", [[("🛑 Stop this video", f"lx:{job_id}")]])
        try:
            longvideo.assemble(c, j)
            self._long_review(c, longvideo.load(c, job_id))
        except longvideo.Cancelled:
            telegram.send("🛑 Stopped. That long video won't be made or uploaded.")

    def _long_review(self, c, j: dict):
        from . import longvideo
        try:
            longvideo.review(c, j)
        except longvideo.Cancelled:
            telegram.send("🛑 Stopped. Nothing was left on YouTube.")

    def long_voice(self, ctx, job_id: int, file_id: str):
        from . import longvideo
        tmp = longvideo.folder(ctx, job_id) / "incoming.ogg"
        if not telegram.download(file_id, tmp):
            return self.reply("Couldn't download the voice note. Send it again.")
        job = longvideo.load(ctx, job_id)
        if not job or job.get("status") in ("cancelled", "published"):
            db.kv_set(ctx.db, "await", "")
            return self.reply("That video was cancelled.")
        done = longvideo.add_voice(ctx, job, tmp)
        if done:
            db.kv_set(ctx.db, "await", "")
            self.bg(lambda c: self._long_build(c, job_id))
        else:
            self.reply(f"✅ Part {job['next']}/{len(job['sections'])} saved.")
            self._long_prompt(ctx, job)

    def long_callback(self, ctx, kind: str, arg: str) -> str:
        from . import longvideo
        parts = arg.split(":")
        if kind == "lt":
            i = int(parts[0]) if parts[0].isdigit() else -1
            if 0 <= i < len(longvideo.IDEAS):
                self.long_start(ctx, longvideo.IDEAS[i])
                return "Planning…"
            return "?"
        if not parts[0].isdigit():
            return "?"
        job = longvideo.load(ctx, int(parts[0]))
        if not job:
            return "That video doesn't exist any more"
        jid = job["id"]
        if kind == "lv" and len(parts) > 1:
            job["voice"], job["status"] = parts[1], "voicing"
            longvideo.save(ctx, job)
            if parts[1] == "me":
                self._long_prompt(ctx, job)
                return "🎙 Record part 1"

            def ai_all(c):
                j = longvideo.load(c, jid)
                try:
                    longvideo.ai_voice(c, j)
                except longvideo.Cancelled:
                    return
                self._long_build(c, jid)
            self.bg(ai_all)
            return "🤖 Making the AI voice…"
        if kind in ("la", "lr"):
            def ai_some(c):
                j = longvideo.load(c, jid)
                try:
                    done = longvideo.ai_voice(c, j, only=None if kind == "lr" else j["next"])
                except longvideo.Cancelled:
                    return
                if done:
                    db.kv_set(c.db, "await", "")
                    self._long_build(c, jid)
                else:
                    self._long_prompt(c, longvideo.load(c, jid))
            self.bg(ai_some)
            return "🤖 AI voice…"
        if kind == "tp" and len(parts) > 1 and parts[1].isdigit():
            job["thumb_pick"] = int(parts[1])
            longvideo.save(ctx, job)
            return f"✅ Thumbnail {int(parts[1]) + 1}"
        if kind == "lu":
            if not longvideo.yt_account(ctx):
                self.reply("Connect YouTube first: /youtube")
                return "Not connected"
            self.bg(lambda c: self._long_review(c, longvideo.load(c, jid)))
            return "Uploading…"
        if kind == "lp":
            if not job.get("yt_id"):
                return "Not uploaded yet"
            self.bg(lambda c: telegram.send(longvideo.publish(c, longvideo.load(c, jid))))
            return "🚀 Publishing…"
        if kind == "lx":
            if job.get("status") in ("cancelled", "published"):
                return "Already " + job["status"]
            busy = job.get("status") in ("assembling", "voicing", "planning", "ready")
            if job.get("yt_id") and job.get("status") == "review":
                def drop(c):
                    from .services.youtube import YTChannel
                    acc = next(a for a in c.cfg.get("accounts", []) if a["id"] == job["yt_account"])
                    YTChannel(c, acc).delete(job["yt_id"])
                    telegram.send("🗑 Deleted from YouTube.")
                self.bg(drop)
            job["status"] = "cancelled"
            longvideo.save(ctx, job)
            if (self._awaiting(ctx) or {}).get("kind") == "lvoice":
                db.kv_set(ctx.db, "await", "")
            if busy:
                self.reply(f"🛑 Stopping \"{job.get('title') or job['topic']}\"… it stops at the next step and "
                           "won't upload anything.")
            return "Cancelled"
        return "?"

    # ---------------------------------------------------------------- 📸 info posts (you post them by hand)
    def info_cmd(self, ctx, args: list[str], raw: str = ""):
        text = " ".join(args).strip() if text_is_cmd(raw) else " ".join(re.sub(
            r"(?i)\b(info|photo|image|carousel|slides?)(\s+post)?\b|\b(bana\s*do|banao|bana|chahiye|please|plz)\b",
            " ", raw).split())
        link = actions.parse_link(text)
        urls = [u for u in re.findall(r"https?://\S+", text) if not actions.parse_link(u)]
        topic = " ".join(re.sub(r"https?://\S+", " ", text).split())
        if not link and not urls and not topic:
            return self.show(view_info(ctx))
        return self.info_start(ctx, topic, link=link, urls=urls, raw=text)

    def info_start(self, ctx, topic: str, link: dict | None = None, urls: list[str] = (), raw: str = ""):
        from . import infopost
        job = infopost.new(ctx, topic or (link and "from video") or "", url=link["url"] if link else None)
        if link:
            self.reply(f"📸 Watching that video for locations, cheats and tips (2-4 min)… #{job['id']}")
        else:
            self.reply(f"📸 Reading guide pages about \"{job['topic']}\" and checking facts (1-3 min)… #{job['id']}")
        jid = job["id"]

        def run(c):
            j = infopost.load(c, jid)
            err = infopost.make_from_video(c, j, link["url"], link["video_id"], raw) if link else \
                infopost.make(c, j, urls)
            if err:
                j = infopost.load(c, jid)
                j["status"] = "failed" if not j.get("items") else "needs_ok"
                infopost.save(c, j)
                rows = [[("➕ Use 1-source things (I'll check)", f"ip:{jid}:loose")]] \
                    if any(not i.get("used") for i in j.get("items") or []) else []
                telegram.send(f"📸 {err}", rows + [[("💡 Topic ideas", "v:info")]])
                return
            self._info_finish(c, jid)
        self.bg(run)

    def _info_finish(self, c, jid: int, intro: str = ""):
        from . import infopost
        telegram.typing("upload_photo")
        j = infopost.finish(c, infopost.load(c, jid))
        infopost.deliver(c, j, intro=intro)

    def info_change(self, ctx, jid: int, text: str):
        from . import infopost
        self.reply("✏️ Changing it…")

        def run(c):
            j = infopost.load(c, jid)
            if not j:
                return
            note = infopost.apply_change(c, j, text)
            if note.startswith("🤔"):
                telegram.send(note, [[("✏️ Try again", f"ip:{jid}:edit")]])
                return
            if note != "✅ Done":
                telegram.send(note)
            self._info_finish(c, jid, intro="✏️ Updated")
        self.bg(run)

    def info_voice(self, ctx, jid: int, file_id: str):
        self.reply("🎧 Sun raha hoon…")

        def run(c):
            from . import edits
            tmp = c.data / "voice" / f"info_{jid}.ogg"
            if not telegram.download(file_id, tmp):
                telegram.send("Couldn't download the voice note. Try again.")
                return
            try:
                text = edits.transcribe_voice(c, tmp)
            finally:
                tmp.unlink(missing_ok=True)
            if not text:
                telegram.send("🎧 Kuch sunai nahi diya. Dobara bolo ya likh do.", [[("✏️ Change", f"ip:{jid}:edit")]])
                return
            telegram.send(f"🗣 \"{text[:300]}\"")
            self.info_change(c, jid, text)
        self.bg(run)

    def info_callback(self, ctx, kind: str, arg: str) -> str:
        from . import infopost
        if kind == "ii":
            i = int(arg) if arg.isdigit() else -1
            if 0 <= i < len(infopost.IDEAS):
                self.info_start(ctx, infopost.IDEAS[i][1])
                return "📸 Making it…"
            return "?"
        parts = arg.split(":")
        if not parts[0].isdigit() or len(parts) < 2:
            return "?"
        job = infopost.load(ctx, int(parts[0]))
        if not job:
            return "That post doesn't exist any more"
        jid, act = job["id"], parts[1]
        if act == "edit":
            self._ask(ctx, "ipedit", jid)
            self.reply(f"✏️ What should change in post #{jid}? Type or send a voice note, e.g.:\n"
                       "• \"title: 5 FREE SUPERCARS\"\n• \"3 number hatao\"\n• \"question funny karo\"\n"
                       "• \"2 aur 4 ki jagah badlo\"\n(I can reword, remove or reorder; I never add facts that "
                       "weren't checked.)")
            return "Type the change"
        if act == "hd":
            self.bg(lambda c: telegram.send_album([Path(p) for p in infopost.load(c, jid).get("slides") or []],
                                                  caption=f"📎 Post #{jid}: full-quality files", kind="document"))
            return "📎 Sending files"
        if act == "mus":
            want = not job.get("reel_has_music")

            def remix(c):
                j = infopost.load(c, jid)
                j["music"] = want
                infopost.save(c, j)
                out = infopost.reel(c, j, with_music=want)
                j = infopost.load(c, jid)
                if want and not j.get("reel_has_music"):
                    telegram.send("🎵 Your BGM library is empty, so the reel stays silent. Send me mp3s (/music), or "
                                  "add an Instagram song while posting.")
                telegram.send_video(out, caption="🎬 Reel " + ("with music" if j.get("reel_has_music") else
                                                              "without music (add an Instagram song while posting)"),
                                    buttons=infopost.buttons(j))
            self.bg(remix)
            return "🎬 Making the reel…"
        if act == "loose":
            def loose(c):
                n = infopost.relax(c, infopost.load(c, jid))
                if n < 1:
                    telegram.send("Nothing usable was found, even on 1 site. Try another topic or send a link.")
                    return
                self._info_finish(c, jid, intro="➕ With 1-source things (⚠️ check them before posting)")
            self.bg(loose)
            return "➕ Adding them…"
        if act == "redo":
            def redo(c):
                j = infopost.load(c, jid)
                err = infopost.make_from_video(c, j, j["url"], j["video_id"]) if j.get("video_id") else \
                    infopost.make(c, j, temperature=0.7)
                if err:
                    telegram.send(f"📸 {err}")
                    return
                self._info_finish(c, jid, intro="🔁 Remade")
            self.bg(redo)
            return "🔁 Remaking…"
        if act == "more":
            topic = job["topic"] if job.get("topic") and job["topic"] != "from video" else ""
            if job.get("video_id") and not topic:
                self.info_start(ctx, "", link={"url": job["url"], "video_id": job["video_id"]})
            else:
                self.info_start(ctx, topic or "useful tips")
            return "📸 Part 2…"
        if act == "done":
            job["status"] = "posted"
            infopost.save(ctx, job)
            return "✅ Marked as posted"
        if act == "del":
            job["status"] = "deleted"
            infopost.save(ctx, job)
            import shutil
            shutil.rmtree(infopost.folder(ctx, jid), ignore_errors=True)
            return "🗑 Deleted"
        return "?"

    # ---------------------------------------------------------------- 🎨 channel setup
    def channel_start(self, ctx, hint: str = ""):
        self.reply("🎨 Making your channel kit: names, handles, About text, keywords…")

        def run(c):
            from . import channelkit
            kit = channelkit.save(c, {**channelkit.ideas(c, hint), "hint": hint})
            telegram.send("🎨 Pick a channel name (YouTube + Instagram). Or type your own:\n\n" +
                          "\n".join(f"{i}. {n}  ·  @{h}" for i, (n, h) in
                                    enumerate(zip(kit["names"], kit["handles"] + [""] * 5), 1)),
                          [[(str(i), f"cn:{i - 1}") for i in range(1, len(kit["names"]) + 1)],
                           [("✏️ My own name", "cn:own"), ("🔁 New ideas", "cw:new")]])
        self.bg(run)

    def _channel_assets(self, ctx):
        self.reply("🎨 Designing profile pictures and banners…")

        def run(c):
            from . import channelkit
            kit = channelkit.make_assets(c, channelkit.load(c))
            for k, p in enumerate(kit["avatars"]):
                telegram.send_photo(Path(p), f"Profile picture {k + 1}", buttons=[[(f"✅ Use picture {k + 1}", f"ca:{k}")]])
            for k, p in enumerate(kit["banners"]):
                telegram.send_photo(Path(p), f"Banner {k + 1}", buttons=[[(f"✅ Use banner {k + 1}", f"cb:{k}")]])
            telegram.send(f"📝 About text:\n\n{kit['about']}\n\n🔑 Keywords: {', '.join(kit['keywords'])}\n\n"
                          "Tap the picture + banner you like, then:", [[("🚀 Set up the channel", "cc:go")]])
        self.bg(run)

    def channel_callback(self, ctx, kind: str, arg: str) -> str:
        from . import channelkit
        kit = channelkit.load(ctx)
        if kind == "cw":
            self.channel_start(ctx, kit.get("hint", ""))
            return "New ideas…"
        if not kit:
            return "Send /channel first"
        if kind == "cn":
            if arg == "own":
                self._ask(ctx, "chname")
                self.reply("✏️ Type the channel name (max 30 characters).")
                return "Type it"
            i = int(arg) if arg.isdigit() else -1
            if not 0 <= i < len(kit.get("names", [])):
                return "?"
            kit["name"] = kit["names"][i]
            kit["handle"] = "@" + kit["handles"][i] if i < len(kit.get("handles", [])) else ""
            channelkit.save(ctx, kit)
            self._channel_assets(ctx)
            return f"✅ {kit['name']}"
        if kind in ("ca", "cb") and arg.isdigit():
            kit["pick_avatar" if kind == "ca" else "pick_banner"] = int(arg)
            channelkit.save(ctx, kit)
            if kind == "ca":  # full-quality file to upload as the profile picture
                telegram.send_document(Path(kit["avatars"][int(arg)]), "Save this and use it as the profile picture "
                                                                       "(YouTube + Instagram).")
            return f"✅ {'Picture' if kind == 'ca' else 'Banner'} {int(arg) + 1}"
        if kind == "cc":
            if not kit.get("name"):
                return "Pick a name first"
            self.bg(lambda c: self._channel_apply(c))
            return "Setting up…"
        return "?"

    def _channel_apply(self, c):
        from . import channelkit
        kit = channelkit.load(c)
        acc = channelkit.yt_account(c)
        if not acc:
            telegram.send("▶️ Connect YouTube first (/youtube), then tap 🚀 Set up the channel again.\n\n" +
                          channelkit.manual_steps(c, kit, has_channel=False))
            return
        ch = channelkit.channel_info(c, acc)
        if not ch:
            telegram.send(channelkit.manual_steps(c, kit, has_channel=False),
                          [[("✅ Channel created", "cc:go")]])
            return
        telegram.send(f"🚀 Setting up \"{ch['snippet']['title']}\"…")
        report = channelkit.apply(c, acc, kit)
        telegram.send("\n".join(["🎨 Channel setup:"] + report))
        telegram.send(channelkit.manual_steps(c, kit, has_channel=True))

    # ---------------------------------------------------------------- ▶️ YouTube from the phone
    def youtube_connect(self, ctx):
        from . import ytconnect
        acc = ytconnect.account(ctx)
        if not acc:
            return self.reply("There's no YouTube account in your config (yt_main). Run GO.bat step 1 and answer yes to YouTube.")
        if not ytconnect.client_path(ctx).exists():
            return self.reply(
                "▶️ Connect YouTube from the phone (one-time setup, ~3 min, free):\n"
                "1. Chrome → ⋮ → Desktop site → console.cloud.google.com (log in as arjunasculture… / your ClipFactory "
                "project).\n2. APIs & Services → Credentials → + Create credentials → OAuth client ID.\n"
                "3. Application type: TVs and Limited Input devices → Create → DOWNLOAD JSON.\n"
                "4. Send that .json file here (as a file). I keep it in secrets.\n"
                "Also check: OAuth consent screen → Publishing status = In production (or add the channel's Gmail as a "
                "test user), and YouTube Data API v3 is enabled.")
        self.reply("▶️ Getting a login code from Google…")

        def run(c):
            try:
                st = ytconnect.start(c)
            except Exception as e:
                telegram.send(f"❌ {str(e)[:300]}")
                return
            telegram.send(f"1. Open {st['verification_url']} on this phone\n2. Enter the code:  {st['user_code']}\n"
                          "3. Choose the Google account that owns the YouTube channel → Allow.\n"
                          "(If Google says 'app isn't verified': Advanced → Go to ClipFactory.) I'm waiting…")
            telegram.send(ytconnect.poll(c, st, acc))
        self.bg(run)

    def mediakit(self, ctx):
        self.reply("🧾 Making your media kit…")

        def run(c):
            from . import growth
            telegram.send_photo(growth.media_kit(c), "Media kit: send this to brands. Numbers update every time.")
        self.bg(run)

    def bio(self, ctx):
        self.reply("✍️ Writing bio ideas…")

        def run(c):
            from .v2.gemini import Gemini
            gem = Gemini(c)
            res = gem.text_json('Write 3 Instagram bio options (max 150 characters each) for an Indian Hinglish GTA 6 '
                                'and gaming reels page that posts daily clips with credit to creators. Each: niche, '
                                'promise (daily clips), a call to follow. No links, no @handles. Return JSON only: '
                                '{"bios":["...","...","..."]}', service="gemini_text", temperature=0.8) \
                if gem.available("gemini_text") else None
            bios = (res or {}).get("bios") or []
            from . import safety
            telegram.send("✍️ Bio ideas (copy one into Instagram > Edit profile):\n\n" +
                          "\n\n".join(f"{i}. {safety.clean_ai_text(b)}" for i, b in enumerate(bios, 1))
                          if bios else "Couldn't write bios right now (Gemini limit). Try later.")
        self.bg(run)

    # ---------------------------------------------------------------- actions with feedback
    def do_post_now(self, ctx, rid: int | None, mid: int | None = None):
        kick, msg = actions.post_now(ctx, rid)
        if kick:
            self.kick("publish")
        buttons = [[("▶️ Resume posting", "do:resume")]] if "paused" in msg else [[("📅 Queue", "v:queue")]]
        return self.reply(msg, buttons) if not mid else self.show((msg, buttons), mid)

    def health(self, ctx, fix: bool = False):
        self.reply("🩺 Fixing what I can… (can take a few minutes)" if fix else "🩺 Checking everything…")
        telegram.typing()

        def run(c):
            from . import doctor
            rep = doctor.run(c, fix=fix, online=True)
            bad = [x for x in rep if x["level"] in ("error", "warn")]
            txt = doctor.render(rep, plain=True)
            buttons = [[("🛠 Fix automatically", "cf:fix")]] if bad and not fix else []
            telegram.send(txt[-3900:], buttons + [[("🏠 Menu", "v:home")]])
        self.bg(run)

    # ---------------------------------------------------------------- buttons
    def callback(self, ctx, data: str, mid: int | None = None) -> str:
        kind, _, arg = data.partition(":")
        # approval cards (and the old "approve:12" / "reject:12" buttons on earlier messages)
        if kind in ("ap", "approve") and arg.isdigit():
            return actions.approve(ctx, int(arg))
        if kind in ("rj", "reject") and arg.isdigit():
            return actions.reject(ctx, int(arg))
        if kind == "pn" and arg.isdigit():
            kick, msg = actions.post_now(ctx, int(arg))
            if kick:
                self.kick("publish")
            else:
                self.reply(msg)
            return "⚡ Posting now" if kick else msg[:150]
        if kind == "hd" and arg.isdigit():
            self._ask(ctx, "heading", int(arg))
            self.reply(f"✏️ Send the new heading for reel #{arg} (max ~8 words, Hinglish is fine).\n/cancel keeps "
                       "the old one.")
            return "Type the new heading"
        if kind == "lk" and arg.isdigit():
            msg = actions.rerender(ctx, int(arg))
            self.kick("production")
            self.reply(msg)
            return "🎨 Re-editing"
        if kind == "mk" and len(arg) == 11:  # 🎬 on a search result
            self.add_link(ctx, actions.parse_link(f"https://youtu.be/{arg}"))
            return "Adding…"
        if kind in ("ed", "hi", "cv", "cp", "ec", "eh", "et", "ea", "ex", "ev", "hk", "ck", "sg", "sq", "sp", "sn", "ep"):
            return self.edit_callback(ctx, kind, arg, mid)
        if kind == "mz" and arg:
            return self.save_audio(ctx, arg)
        if kind in ("lt", "lv", "la", "lr", "lx", "lp", "lu", "tp"):
            return self.long_callback(ctx, kind, arg)
        if kind in ("cn", "ca", "cb", "cc", "cw"):
            return self.channel_callback(ctx, kind, arg)
        if kind in ("ii", "ip"):
            return self.info_callback(ctx, kind, arg)
        if kind == "lfnow" and arg.isdigit():
            sid = int(arg)

            def now(c):
                from .v2 import longform
                n, msg = longform.reels_now(c, sid)
                telegram.send(msg, [[("📅 Queue", "v:queue"), ("📊 Status", "v:status")]] if n else None)
            self.bg(now)
            return "🎬 Making them…"
        if kind == "cr" and arg:
            from . import growth
            return growth.send_reply(ctx, arg)
        if kind == "cw" and arg:
            self._ask(ctx, "creply", arg)
            self.reply("✏️ Type your reply to that comment (no links). /cancel to stop.")
            return "Type your reply"
        if kind == "ci":
            return "Skipped"
        if kind == "sec":
            return "👍 Thanks"
        if kind == "dn" and arg:  # setup checklist: mark a manual item done / not done
            cur = db.kv_get(ctx.db, f"done:{arg}") == "1"
            db.kv_set(ctx.db, f"done:{arg}", "" if cur else "1")
            self.show(view_setup(ctx), mid)
            return "Updated"
        if kind == "pf" and arg:
            from .stages import channels
            name = next((c["name"] for c in channels.listed(ctx) if c["id"] == arg), arg)
            self._ask(ctx, "proof", extra={"cid": arg, "name": name})
            self.reply(f"📎 Send the screenshot of {name}'s permission as a photo.")
            return "Send the screenshot"
        if kind == "vd" and arg:
            from . import voicelines
            voicelines.remove(ctx, arg)
            self.show(view_voice(ctx), mid)
            return "Removed"
        if kind == "ap1" and arg.isdigit():  # batch approval list
            msg = actions.approve(ctx, int(arg))
            self.show(view_pending(ctx), mid)
            return msg
        if kind == "rj1" and arg.isdigit():
            msg = actions.reject(ctx, int(arg))
            self.show(view_pending(ctx), mid)
            return msg
        if kind == "wc" and arg:  # 👀 on a search result
            self.watch_channel(ctx, f"https://www.youtube.com/channel/{arg}")
            return "Adding channel…"
        if kind == "uw" and arg:
            from .stages import channels
            msg = channels.remove(ctx, arg)
            self.show(view_watching(ctx), mid)
            return msg[:150]
        if kind == "lvstop" and arg:
            from .stages.live import _RECORDERS
            rec = _RECORDERS.get(arg)
            if rec:
                rec.stop()
                return "⏹ Stopping. Moments already found still get posted."
            return "Not recording that stream"
        if kind == "pv" and arg.isdigit():
            self.bg(send_preview, int(arg))
            return "Sending the video…"
        if kind == "sk" and arg.isdigit():
            msg = actions.skip_post(ctx, int(arg))
            self.show(view_queue(ctx), mid)
            return msg[:150]
        if kind == "rs" and arg.isdigit():
            msg = actions.rescan_source(ctx, int(arg))
            self.kick("production")
            self.reply(msg)
            return "🔁 On it"
        if kind == "rt":  # first-link rights answer
            basis, _, vid = arg.partition(":")
            if basis in RIGHTS_BASIS:
                db.kv_set(ctx.db, "default_rights", basis)
                link = json.loads(db.kv_get(ctx.db, f"pending_link:{vid}") or "{}")
                if link:
                    self.show(("🔎 Checking the video…", []), mid)
                    self.bg(self._queue_link, link, basis, mid)
            return "Saved"
        # views
        if kind == "v":
            views = {"home": view_home, "status": view_status, "queue": view_queue, "pending": view_pending,
                     "watching": view_watching, "setup": view_setup, "creators": view_creators, "voice": view_voice,
                     "music": view_music, "long": view_long, "info": view_info,
                     "videos": view_videos, "settings": view_settings, "help": lambda c: (HELP, [[("🏠 Menu", "v:home")]])}
            if arg == "health":
                self.health(ctx)
                return "Checking…"
            if arg in views:
                self.show(views[arg](ctx), mid)
            return " "
        if kind == "do":
            if arg == "postnow":
                self.do_post_now(ctx, None)
                return " "
            if arg in ("pause", "resume"):
                msg = set_paused(ctx, arg == "pause")
                self.show(view_home(ctx), mid)
                return msg[:150]
            if arg == "resend":
                from .stages import selfheal
                self.bg(lambda c: telegram.send(
                    f"📨 Sent {n} reel(s) again" if (n := selfheal.resend_approvals(c, force=True)) else
                    "No reels waiting for approval"))
                return "Sending…"
            if arg == "retry":
                self.reply(retry_all(ctx))
                return "🔁 Retrying"
            if arg == "mediakit":
                self.mediakit(ctx)
                return "Making it…"
            if arg == "ytconnect":
                self.youtube_connect(ctx)
                return "Getting a code…"
        if kind == "st":
            msg = change_setting(ctx, arg)
            self.show(view_music(ctx) if arg in ("mus", "mem", "pol", "igau") else view_settings(ctx), mid)
            return msg
        if kind == "cf":  # "Sure?" step for risky actions
            q = {"approveall": "Approve ALL reels waiting for you?", "fix": "Let me fix problems automatically?",
                 "dryrun": "Switch posting mode?", "stop": "Stop this video? Planned posts from it are cancelled.",
                 "purge": "Remove EVERYTHING from this creator? Planned posts are cancelled and posted reels deleted.",
                 "update": "Install this update now? ClipFactory restarts for a few minutes."}
            key = arg.split(":")[0]
            self.show((f"❓ {q.get(key, 'Sure?')}", [[("✅ Yes", f"y:{arg}"), ("✖️ No", "v:home")]]), mid)
            return " "
        if kind == "y":
            from . import settings as st_
            if arg.split(":")[0] in st_.RISKY and st_.pin_set(ctx):
                self._ask(ctx, "pin", extra={"action": arg, "mid": mid})
                self.reply("🔒 Send your PIN to confirm.")
                return "PIN needed"
            return self.confirmed(ctx, arg, mid)
        if kind == "banner":
            from .stages.branding import apply_banner
            return apply_banner(ctx, arg)
        return " "

    def edit_callback(self, ctx, kind: str, arg: str, mid: int | None) -> str:
        from . import edits
        parts = arg.split(":")
        if not parts[0].isdigit():
            return "?"
        rid = int(parts[0])
        if kind == "ed":
            self._ask(ctx, "edit", rid)
            self.show(view_edit(ctx, rid))  # always a new message: the card above is a video
            return "🛠 Edit menu"
        if kind == "hi":
            self.hook_ideas(ctx, rid)
            return "Writing ideas…"
        if kind == "hk" and len(parts) > 1:
            ideas = json.loads(db.kv_get(ctx.db, f"hookideas:{rid}") or "[]")
            i = int(parts[1]) if parts[1].isdigit() else -1
            if not 0 <= i < len(ideas):
                return "That list is old: tap 💡 again"
            msg = edits.apply(ctx, rid, [{"op": "hook", "text": ideas[i]}])
            self.kick("production")
            self.reply(msg)
            return "✏️ " + ideas[i][:60]
        if kind == "cv":
            self.cover_picker(ctx, rid)
            return "Making choices…"
        if kind == "ck" and len(parts) > 1:
            times = json.loads(db.kv_get(ctx.db, f"coverpick:{rid}") or "[]")
            i = int(parts[1]) if parts[1].isdigit() else -1
            if not 0 <= i < len(times):
                return "That picture is old: tap 🖼 again"
            msg = edits.apply(ctx, rid, [{"op": "cover_time", "t": times[i]}])
            self.kick("production")
            self.reply(msg)
            return f"🖼 Frame {i + 1}"
        if kind == "cp":
            self._ask(ctx, "cover_photo", rid)
            self.reply(f"📷 Send the cover picture for #{rid} as a photo (not as a file). It's used as you send it.")
            return "Send the picture"
        if kind in ("ec", "eh", "et"):
            ask = {"ec": ("ecap", "📝 Send the new caption (your text is used as written; credit + hashtags are added "
                                  "if missing)."),
                   "eh": ("etags", "#️⃣ Send up to 5 hashtags, e.g.  gta6 gta6india technogamerz"),
                   "et": ("eytt", "▶️ Send the YouTube title (max ~90 characters).")}[kind]
            self._ask(ctx, ask[0], rid)
            self.reply(ask[1] + "\n/cancel keeps the old one.")
            return "Type it"
        if kind == "ev" and len(parts) >= 3:
            key, val = parts[1], parts[2]
            op = {"ts": lambda: {"op": "trim", "start": float(val), "end": 0},
                  "te": lambda: {"op": "trim", "start": 0, "end": float(val)},
                  "mu": lambda: {"op": "music", "value": "toggle" if val == "t" else "change"},
                  "cs": lambda: {"op": "captions", "value": {"up": "bigger", "dn": "smaller"}.get(val, "off")},
                  "vi": lambda: {"op": "voice_intro", "value": "toggle"},
                  "mm": lambda: {"op": "meme", "value": "toggle"},
                  "lk": lambda: {"op": "look", "value": "next"}}.get(key)
            if not op:
                return "?"
            edits.add_draft(ctx, rid, op())
            self.show(view_edit(ctx, rid), mid)
            return "Added: tap 🎬 when ready"
        if kind == "sg":
            from . import music
            self._ask(ctx, "song", rid)
            self.reply("🎶 Which song? Tap one, or type a song / artist name (Instagram's licensed music).",
                       [[(k.title(), f"sq:{rid}:{k}") for k in list(music.QUICK)[:3]],
                        [(k.title(), f"sq:{rid}:{k}") for k in list(music.QUICK)[3:]] + [("🚫 No song", f"sn:{rid}")]])
            return "Pick or type"
        if kind == "sq" and len(parts) > 1:
            from . import music
            db.kv_set(ctx.db, "await", "")
            self.song_search(ctx, rid, music.QUICK.get(parts[1]))
            return "Searching…"
        if kind == "sp" and len(parts) > 1:
            from . import music
            songs = json.loads(db.kv_get(ctx.db, f"songs:{rid}") or "[]")
            i = int(parts[1]) if parts[1].isdigit() else -1
            if not 0 <= i < len(songs):
                return "That list is old: tap 🎶 again"
            r = ctx.db.execute("SELECT variant FROM renders WHERE id=?", (rid,)).fetchone()
            kind_ = json.loads((r["variant"] if r else None) or "{}").get("type") or ""
            msg = edits.apply(ctx, rid, [{"op": "ig_audio", "audio": music.song_config(songs[i], kind_)}])
            self.kick("production")
            self.reply(f"🎶 {songs[i]['title']}: {msg}")
            return "🎶 " + songs[i]["title"][:50]
        if kind == "sn":
            msg = edits.apply(ctx, rid, [{"op": "ig_audio", "audio": None}])
            self.reply(msg)
            return "No song"
        if kind == "ep":
            self._ask(ctx, "epoll", rid)
            self.reply("📊 Send 2-4 poll answers separated by / (e.g.  Jason / Lucia ). The caption's question is the "
                       "poll question. Send  off  to remove the poll.\n/cancel keeps it as it is.")
            return "Type the answers"
        if kind == "ea":
            ops = edits.draft(ctx, rid)
            edits.clear_draft(ctx, rid)
            if not ops:
                return "Nothing to apply"
            msg = edits.apply(ctx, rid, ops)
            self.kick("production")
            self.show((msg, [[("🏠 Menu", "v:home")]]), mid)
            return "🎬 Re-editing"
        if kind == "ex":
            edits.clear_draft(ctx, rid)
            self.show(view_edit(ctx, rid), mid)
            return "Cleared"
        return "?"

    def save_audio(self, ctx, mood: str) -> str:
        from . import music, voicelines
        p = json.loads(db.kv_get(ctx.db, "pending_audio") or "{}")
        if not p.get("file_id"):
            return "Send the file again"
        db.kv_set(ctx.db, "pending_audio", "")
        tmp = ctx.data / "music" / "incoming" / (Path(p.get("name") or "track.mp3").name)
        if not telegram.download(p["file_id"], tmp):
            self.reply("Couldn't download it. Send it again.")
            return "Failed"
        try:
            if mood == "voice":
                out = voicelines.save(ctx, tmp)
                self.reply(f"🎙 Saved as a voice line ({out.name}).")
                return "Voice line"
            out = music.save_upload(ctx, tmp, mood, p.get("name") or "track.mp3")
        finally:
            tmp.unlink(missing_ok=True)
        n = music.counts(ctx)
        self.reply(f"🎵 Added to {music.MOOD_LABEL.get(mood, mood)}: {out.name}\nLibrary: " +
                   ", ".join(f"{music.MOOD_LABEL[m]} {n[m]}" for m in music.MOODS))
        return "Added"

    def confirmed(self, ctx, arg: str, mid: int | None, checked: bool = False) -> str:
        key, _, rest = arg.partition(":")
        if key == "purge" and rest:
            from . import creators
            self.show(("🧹 Removing…", []), mid)
            self.bg(lambda c: telegram.send(creators.purge(c, rest)))
            return "Removing"
        if key == "update" and rest:
            from . import selfupdate
            zp = ctx.data / "updates" / rest
            if not zp.exists():
                self.show(("That update file is gone. Send it again.", []), mid)
                return "Missing file"
            try:
                pkg = selfupdate.unpack(zp)
                selfupdate.launch(pkg)
            except Exception as e:
                self.show((f"⚠️ Couldn't start the update: {str(e)[:200]}", []), mid)
                return "Failed"
            self.show(("📦 Installing… ClipFactory will go quiet for a few minutes, then I'll tell you the result.",
                       []), mid)
            return "Installing"
        if key == "approveall":
            n = actions.approve_all(ctx)
            self.show((f"✅ Approved {n} reel(s)", [[("🏠 Menu", "v:home")]]), mid)
        elif key == "fix":
            self.show(("🛠 Fixing…", []), mid)
            self.health(ctx, fix=True)
        elif key == "stop" and rest.isdigit():
            self.show((actions.stop_source(ctx, int(rest)), [[("🎬 My videos", "v:videos")]]), mid)
        elif key == "dryrun":
            cur = ctx.dry_run
            db.kv_set(ctx.db, "dry_run_override", "off" if cur else "on")
            self.show((("🟢 LIVE mode: reels really post now." if cur else
                        "🧪 TEST mode: nothing really posts (videos are saved on the laptop).") +
                       "\nTakes effect within a few minutes.", [[("⚙️ Settings", "v:settings")]]), mid)
        elif key == "restart":
            db.kv_set(ctx.db, "restart_requested", "1")
            self.show(("♻️ Restarting within ~5 minutes. I'll say 🟢 when I'm back.", []), mid)
        return "Done"

    # ---------------------------------------------------------------- loop
    def loop(self) -> None:
        if not telegram.configured():
            return
        owner = str(telegram.owner())
        try:
            telegram.set_commands(COMMANDS)
        except Exception:
            pass
        wait = 5
        told_409 = False
        while True:
            self.pulse()
            try:
                res = telegram.call("getUpdates", http_timeout=60, offset=self.offset, timeout=50,
                                    allowed_updates=["message", "callback_query"])
                if not res or not res.get("ok", False):
                    # None = no internet; 409 = another program is reading this bot's messages
                    if res and res.get("error_code") == 409:
                        print("Telegram: another ClipFactory copy is running (409). Close the extra window.")
                        if not told_409:
                            told_409 = True
                            telegram.send("⚠️ Two copies of ClipFactory (or another program) are reading this bot, so "
                                          "some of your messages get lost. Close the extra ClipFactory window.")
                    time.sleep(wait)
                    wait = min(wait * 2, 120)
                    continue
                wait = 5
                for u in res.get("result", []):
                    self.offset = u["update_id"] + 1
                    self.dispatch(u, owner)
            except Exception as e:
                self.log_error(e)
                time.sleep(10)

    def pulse(self) -> None:
        """Doctor reads this to tell 'bot alive' from 'bot dead' (getMe working doesn't prove we're polling)."""
        try:
            c = self.make_ctx()
            (c.data / "bot_pulse").write_text(iso(utcnow()), encoding="utf-8")
            c.db.close()
        except Exception:
            pass

    def log_error(self, e: Exception) -> None:
        try:
            c = self.make_ctx()
            c.log.exception("telegram bot loop: %s", e)
            c.db.close()
        except Exception:
            pass

    def dispatch(self, u: dict, owner: str) -> None:
        ctx = self.make_ctx()
        q = u.get("callback_query")
        try:
            if "message" in u and str(u["message"]["chat"]["id"]) == owner:
                m = u["message"]
                doc = m.get("document") or {}
                is_audio_doc = str(doc.get("mime_type") or "").startswith("audio/") or \
                    str(doc.get("file_name") or "").lower().endswith((".mp3", ".m4a", ".wav", ".aac"))
                if m.get("voice"):
                    self.on_voice(ctx, m["voice"]["file_id"])
                elif m.get("audio") or is_audio_doc:
                    a = m.get("audio") or doc
                    self.on_audio(ctx, a["file_id"], a.get("file_name") or a.get("title") or "track.mp3",
                                  int(a.get("file_size") or 0))
                elif m.get("document"):
                    self.on_document(ctx, m["document"])
                elif m.get("photo"):
                    self.on_photo(ctx, m["photo"][-1]["file_id"])
                else:
                    self.handle(ctx, m.get("text") or m.get("caption") or "")
            elif q and str(q["from"]["id"]) == owner:
                mid = (q.get("message") or {}).get("message_id")
                msg = self.callback(ctx, q.get("data", ""), mid)
                telegram.answer(q["id"], msg)
        except Exception as e:
            ctx.log.exception("telegram command failed")
            if q:
                telegram.answer(q["id"], "⚠️ failed")
            telegram.send(f"⚠️ That didn't work: {str(e)[:300]}")
        finally:
            ctx.db.close()


def text_is_cmd(raw: str) -> bool:
    return (raw or "").strip().startswith("/")


def _strip_find_words(raw: str) -> str:
    q = re.sub(r"(?i)^\s*(please\s+)?(find|search)\b[:\s]*", "", raw or "")
    q = re.sub(r"(?i)\b(dhundo|dhoondo|dhundho|khojo|search karo|find karo)\b", " ", q)
    return " ".join(q.split())


# ==================================================================== views (text, buttons)
def _count(ctx, sql: str, *a) -> int:
    return ctx.db.execute(sql, a).fetchone()[0]


def view_home(ctx):
    paused = settings.paused(ctx)
    waiting = _count(ctx, "SELECT COUNT(*) FROM renders WHERE status='awaiting_approval'")
    ready = _count(ctx, "SELECT COUNT(*) FROM renders WHERE status IN ('qa_passed','scheduled')")
    nxt = ctx.db.execute("SELECT scheduled_at FROM posts WHERE status IN ('queued','staged') ORDER BY scheduled_at "
                         "LIMIT 1").fetchone()
    lines = ["🏠 ClipFactory" + ("  🧪 TEST MODE" if ctx.dry_run else ""),
             f"Posting: {'⏸ paused' if paused else '▶️ on'} · Ready reels: {ready}"
             + (f" · Waiting for you: {waiting}" if waiting else ""),
             f"Next post: {actions.when(ctx, nxt['scheduled_at']) if nxt else '-'}",
             "", "Paste a YouTube link any time to make reels."]
    b = [[("📊 Status", "v:status"), ("📅 Queue", "v:queue")],
         [(f"✅ Approvals ({waiting})" if waiting else "✅ Approvals", "v:pending"), ("🎬 Videos", "v:videos")],
         [("⚡ Post next now", "do:postnow"), ("▶️ Resume" if paused else "⏸ Pause", "do:resume" if paused else "do:pause")],
         [("📸 Info post", "v:info"), ("🎬 Long video", "v:long")],
         [("⚙️ Settings", "v:settings"), ("🩺 Health", "v:health")], [("❓ Help", "v:help")]]
    return "\n".join(lines), b


def status_text(ctx) -> str:
    from zoneinfo import ZoneInfo

    from .stages import schedule
    tz = ZoneInfo(ctx.cfg.get("timezone", "Asia/Kolkata"))
    local = utcnow().astimezone(tz)
    day_start = iso(local.replace(hour=0, minute=0, second=0, microsecond=0))
    lines = ["📊 Status" + ("  🧪 TEST MODE: nothing really posts" if ctx.dry_run else "")]
    lines.append(f"Posting: {'⏸ paused' if settings.paused(ctx) else '▶️ on'}")
    for acc in settings.accounts(ctx):
        posted = _count(ctx, "SELECT COUNT(*) FROM posts WHERE account_id=? AND status='posted' AND posted_at>=?",
                        acc["id"], day_start)
        planned = ctx.db.execute("SELECT scheduled_at FROM posts WHERE account_id=? AND status IN ('queued','staged')",
                                 (acc["id"],)).fetchall()
        today = sum(1 for p in planned if parse_iso(p[0]).astimezone(tz).date() == local.date())
        tgt = schedule.effective_target(ctx, acc, local.date())
        why = " (new-page warm-up)" if tgt < settings.daily_target(ctx, acc) and settings.warmup_on(ctx) else ""
        lines.append(f"• {acc['id']}: {posted} posted today, {today} more planned · {tgt}/day{why}")
    nxt = ctx.db.execute("SELECT p.scheduled_at, p.status, p.account_id FROM posts p WHERE p.status IN "
                         "('queued','staged') ORDER BY p.scheduled_at LIMIT 1").fetchone()
    if nxt:
        lines.append(f"Next post: {actions.when(ctx, nxt[0])} ({nxt[2]})" + (" ☁️ uploaded" if nxt[1] == "staged" else ""))
    ready = _count(ctx, "SELECT COUNT(*) FROM renders WHERE status='qa_passed'")
    sched = _count(ctx, "SELECT COUNT(*) FROM posts WHERE status IN ('queued','staged')")
    waiting = _count(ctx, "SELECT COUNT(*) FROM renders WHERE status='awaiting_approval'")
    lines.append(f"Reels: {sched} scheduled · {ready} more ready" + (f" · {waiting} waiting for your OK" if waiting else ""))
    working = ctx.db.execute("SELECT title, video_id, status FROM sources WHERE status IN "
                             "('approved','downloaded','transcribed') ORDER BY priority DESC, id LIMIT 3").fetchall()
    editing = _count(ctx, "SELECT COUNT(*) FROM renders WHERE status IN ('pending','rendered')") + \
        _count(ctx, "SELECT COUNT(*) FROM clips WHERE status='proposed'")
    if working or editing:
        lines.append("Working on: " + (", ".join(f"{actions.short(w[0] or w[1], 28)} "
                                                  f"({actions.STATUS_WORDS.get(w[2], w[2])})" for w in working)
                                       or "-") + (f" · {editing} reels being edited" if editing else ""))
    off = db.kv_get(ctx.db, "offline_since")
    if off:
        lines.append(f"📴 Internet down since {actions.when(ctx, off)}: posts wait, nothing is lost")
    hb = ctx.data / "heartbeat"
    if hb.exists():
        try:
            age = (utcnow() - parse_iso(hb.read_text(encoding="utf-8").strip())).total_seconds() / 60
            lines.append(f"Laptop: alive ({age:.0f} min ago)" if age < 90 else f"⚠️ Laptop last active {age / 60:.1f} h ago")
        except Exception:
            pass
    from .stages.live import _RECORDERS
    for vid, rec in list(_RECORDERS.items()):
        lines.append(f"🔴 Recording live ({rec.quality}): {actions.short(rec.title, 34)} · "
                     f"{rec.ai_until / 60:.0f} min checked by Gemini · {sum(rec.posts_per_acc.values())} posted")
    from .util import read_json
    for r in ctx.db.execute("SELECT video_id, title FROM sources WHERE status='scanning' LIMIT 3").fetchall():
        st = read_json(ctx.data / "sources" / r[0] / "longform.json", {}) or {}
        if st.get("windows"):
            lines.append(f"🎯 Long video: {actions.short(r[1] or r[0], 30)} · Gemini watched "
                         f"{len(st.get('done', []))}/{len(st['windows'])} parts · {len(st.get('moments', []))} moments"
                         + (f" · {st['n_clips']} reels so far" if st.get("n_clips") else "")
                         + (f" · {st['skipped']} part(s) skipped" if st.get("skipped") else ""))
            if st.get("last_error"):
                lines.append(f"   ⚠️ Last try: {actions.short(st['last_error'], 90)} (tries again by itself)")
    try:
        from .v2.gemini import meter
        lines += ["", meter(ctx)]
    except Exception:
        pass
    return "\n".join(lines)


def view_status(ctx):
    from .util import read_json
    b = []
    for r in ctx.db.execute("SELECT id, video_id FROM sources WHERE status='scanning' LIMIT 3").fetchall():
        st = read_json(ctx.data / "sources" / r[1] / "longform.json", {}) or {}
        if len(st.get("moments") or []) > len(st.get("fin") or []):
            b.append([(f"🎬 Reels now from the parts watched ({len(st['done'])}/{len(st.get('windows') or [])})",
                       f"lfnow:{r[0]}")])
    return status_text(ctx), b + [[("🔄 Refresh", "v:status"), ("📅 Queue", "v:queue")], [("🏠 Menu", "v:home")]]


def view_queue(ctx):
    rows = actions.queue_rows(ctx)
    if not rows:
        return ("📅 Nothing scheduled yet.\nPaste a YouTube link to make reels, or check ✅ Approvals.",
                [[("✅ Approvals", "v:pending"), ("🏠 Menu", "v:home")]])
    lines = ["📅 Next posts (☁️ = already uploaded, posts even if the laptop is off)"]
    b = []
    for r in rows:
        title = actions.short(r["hook_text"] or r["title"] or "", 34)
        lines.append(f"#{r['rid']} · {actions.when(ctx, r['scheduled_at'])} · {r['account_id']}"
                     f"{' ☁️' if r['status'] == 'staged' else ''}{' ⏳ posting' if r['status'] == 'posting' else ''}"
                     f"\n   {title}")
        if r["status"] != "posting":
            b.append([(f"👁 #{r['rid']}", f"pv:{r['rid']}"), ("🛠", f"ed:{r['rid']}"), ("⏭ Later", f"sk:{r['pid']}"),
                      ("⚡ Now", f"pn:{r['rid']}")])
    b.append([("🔄 Refresh", "v:queue"), ("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_pending(ctx):
    rows = ctx.db.execute("SELECT r.id, c.hook_text, r.title FROM renders r JOIN clips c ON c.id=r.clip_id "
                          "WHERE r.status='awaiting_approval' ORDER BY r.id LIMIT 15").fetchall()
    approval = "ON" if settings.approval_on(ctx) else "OFF (reels post automatically)"
    if not rows:
        return (f"✅ Nothing waiting for you.\nApproval before posting: {approval}",
                [[("⚙️ Settings", "v:settings"), ("🏠 Menu", "v:home")]])
    lines = [f"✅ {len(rows)} reel(s) waiting for your OK (approval {approval}). Tap ✅/❌ right here, or 👁 to watch."]
    lines += [f"#{r[0]} {actions.short(r[1] or r[2] or '', 40)}" for r in rows]
    b = [[(f"✅ #{r[0]}", f"ap1:{r[0]}"), (f"❌ #{r[0]}", f"rj1:{r[0]}"), ("👁", f"pv:{r[0]}")] for r in rows[:8]]
    return "\n".join(lines), b + [[("📨 Send all as videos", "do:resend")],
                                   [("✅ Approve all", "cf:approveall"), ("🏠 Menu", "v:home")]]


def view_videos(ctx):
    rows = ctx.db.execute("SELECT id FROM sources WHERE status!='new' ORDER BY priority>=10 DESC, id DESC LIMIT 6"
                          ).fetchall()
    if not rows:
        return "🎬 No videos yet. Paste a YouTube link here to start.", [[("🏠 Menu", "v:home")]]
    lines, b = ["🎬 Your videos"], []
    for r in rows:
        s = actions.source_summary(ctx, r["id"])
        row = s["row"]
        lines.append(f"• {actions.short(row['title'] or row['video_id'], 40)}\n   {s['line']}")
        btn = [("🔁 More", f"rs:{row['id']}")]
        if row["status"] not in ("rejected",):
            btn.append(("🛑 Stop", f"cf:stop:{row['id']}"))
        b.append([(f"#{row['id']}", "v:videos")] + btn)
        lines[-1] = lines[-1].replace("• ", f"• #{row['id']} ", 1)
    b.append([("🔄 Refresh", "v:videos"), ("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_settings(ctx):
    paused = settings.paused(ctx)
    ah = settings.auto_approve_hours(ctx)
    b = [[(f"Posting: {'⏸ paused' if paused else '▶️ on'}", "st:pause")],
         [(f"Approve every reel first: {'ON' if settings.approval_on(ctx) else 'OFF'}", "st:approval")],
         [(f"Auto-approve 8+ reels: {'off' if not ah else f'after {ah:g}h'}", "st:auto")]]
    for acc in settings.accounts(ctx):
        t = settings.daily_target(ctx, acc)
        b.append([("➖", f"st:t-:{acc['id']}"), (f"{acc['id']}: {t} reels/day", "st:noop"),
                  ("➕", f"st:t+:{acc['id']}")])
        from .stages.render import edit_style
        prof = next(iter(ctx.cfg.get("profiles", {}).values()), {})
        b.append([(f"🎨 {acc['id']} style: {edit_style(ctx, acc, prof)[0]}", f"st:sty:{acc['id']}")])
    from .stages.live import live_quality
    lq = live_quality(ctx)
    b += [[(f"🔴 Live recording: {lq} ({LQ_NOTE[lq]})", "st:lq")],
          [("📺 Channels I watch", "v:watching")],
          [(f"New-page warm-up: {'ON' if settings.warmup_on(ctx) else 'OFF'}", "st:warmup")],
          [(f"🎙 My voice at the start: {'ON' if (db.kv_get(ctx.db, 'voice_intro') or 'on') == 'on' else 'OFF'}",
            "st:voice")],
          [(f"🧪 Trial reels per day: {settings.trials_per_day(ctx)}", "st:tri"),
           (f"🎨 Weekly colours: {'ON' if (db.kv_get(ctx.db, 'rotate_style') or 'on') == 'on' else 'OFF'}", "st:rot")],
          [("🎵 Music, memes, polls", "v:music")],
          [(f"🎬 Auto long video after big streams: {'ON' if settings.auto_long_on(ctx) else 'OFF'}", "st:alon")],
          [(f"🎙 Auto long video voice: {'AI (fully automatic)' if settings.auto_long_voice(ctx) == 'ai' else 'Mine (bot asks me)'}",
            "st:alvo")],
          [(f"📸 Daily info post (you post it): {'ON' if settings.info_daily_on(ctx) else 'OFF'}", "st:info")],
          [(f"⚡ Long streams: {'Max reels (watches the most)' if settings.stream_mode(ctx) == 'max' else 'Fast (hottest parts only)'}",
            "st:smode")],
          [(f"⚠️ Spoilers: {settings.spoiler_policy(ctx)}", "st:spo"),
           (f"🔄 Auto-refill: {'ON' if (db.kv_get(ctx.db, 'auto_refill') or 'on') == 'on' else 'OFF'}", "st:ref")],
          [(f"Beep gaali in audio: {'ON' if settings.bleep(ctx, _bleep_default(ctx)) == 'strong' else 'OFF'}",
            "st:bleep")],
          [(f"Message me after every post: {'ON' if settings.notify_each_post(ctx) else 'OFF'}", "st:notify")],
          [(f"Content rights: {settings.default_rights(ctx) or 'ask me'}", "st:rights")],
          [(f"Mode: {'🧪 TEST (nothing posts)' if ctx.dry_run else '🟢 LIVE'}", "cf:dryrun")],
          [("🏠 Menu", "v:home")]]
    text = ("⚙️ Settings: tap a button to change it.\n"
            "• Approve first: every reel comes here as a video with ✅/❌\n"
            "• Auto-approve: if you don't answer, good reels (8+/10) post anyway after that time\n"
            "• Warm-up: a new page starts at 4/day and ramps up to your target over 3 weeks\n"
            "• Style: reaction_pro = webcam on top · reaction_auto = full screen · clean = simple")
    return text, b


def safety_name(text: str) -> str:
    from . import safety
    return safety.mask(" ".join(str(text).split()))[:30] or "My Channel"


def view_long(ctx):
    from . import longvideo
    lines = ["🎬 5-6 minute YouTube videos from footage I already found, in your voice.",
             "Send /long <topic>, e.g. /long top 5 hidden cars, or tap an idea:"]
    jobs = longvideo.recent(ctx, 3)
    if jobs:
        lines += ["", "Recent:"] + [f"#{j['id']} {j.get('title') or j['topic']} · {j['status']}" for j in jobs]
    b = [[(t, f"lt:{i}")] for i, t in enumerate(longvideo.IDEAS)]
    b.append([("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_info(ctx):
    from . import infopost
    lines = ["📸 Info posts: slides + caption + a music reel, ready for YOU to post (Instagram carousel + YouTube "
             "post).",
             "Facts only from real guide pages (2 sites must agree) or from a video you send. No fake leaks.",
             "",
             "Send /info <topic>, e.g. /info military base location, /info cheat codes, /info Lucia",
             "or /info <YouTube link> to use real frames from that video. Or tap an idea:"]
    jobs = infopost.recent(ctx, 3)
    if jobs:
        lines += ["", "Recent:"] + [f"#{j['id']} {j.get('title') or j['topic']} · {j['status']}" for j in jobs]
    lines.append(f"\n📅 Daily info post: {'ON (after ' + str(settings.info_hour(ctx)) + ':00)' if settings.info_daily_on(ctx) else 'OFF'}")
    b = [[(label, f"ii:{i}") for i, (label, _) in enumerate(infopost.IDEAS[k:k + 2], start=k)]
         for k in range(0, len(infopost.IDEAS), 2)]
    b.append([(f"📅 Daily: {'ON' if settings.info_daily_on(ctx) else 'OFF'}", "st:info"), ("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_music(ctx):
    from . import music, settings as st_
    n = music.counts(ctx)
    mode = st_.music_mode(ctx)
    lines = ["🎵 Music, memes and polls",
             f"Music: {dict(instagram='🎶 Instagram songs on IG reels (your BGM on YouTube)', bgm='🎵 Only your BGM library', off='🔇 Game sound only')[mode]}",
             "Your BGM library: " + ", ".join(f"{music.MOOD_LABEL[m]} {n[m]}" for m in music.MOODS),
             "➕ Add BGM: send me mp3 files (YouTube Audio Library, Pixabay Music...), then tap the mood.",
             f"😂 Memes on funny/fail reels: {'ON' if st_.memes_on(ctx) else 'OFF'}",
             f"📊 Polls / comment prompts: {dict(auto='polls when there is an either/or question, else a comment prompt', prompt='comment prompts only', off='off')[st_.poll_mode(ctx)]}"]
    if db.kv_get(ctx.db, "ig_audio_off") == "1":
        lines.append("ℹ️ Instagram refused songs on this connection once, so they're paused. Tap to try again.")
    b = [[("🎶 / 🎵 / 🔇 Music mode", "st:mus")], [("😂 Memes on/off", "st:mem"), ("📊 Poll mode", "st:pol")]]
    if db.kv_get(ctx.db, "ig_audio_off") == "1":
        b.append([("🔁 Try Instagram songs again", "st:igau")])
    b.append([("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_edit(ctx, rid: int):
    from . import edits
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    if not r:
        return f"Reel #{rid} doesn't exist (any more).", [[("🏠 Menu", "v:home")]]
    v = json.loads(r["variant"] or "{}")
    acc = next((a for a in ctx.cfg.get("accounts", []) if a["id"] == r["account_id"]), {})
    yt = acc.get("platform") == "youtube"
    lines = [f"🛠 Edit reel #{rid} · {r['account_id']} · {r['status'].replace('_', ' ')}",
             f"Heading: {v.get('hook_text') or '-'}"]
    if r["caption"]:
        lines.append("Caption: " + actions.short((r["caption"] or "").split("\n")[0], 70))
    if isinstance(v.get("ig_audio"), dict):
        lines.append(f"🎶 Song: {v['ig_audio'].get('title')} · {v['ig_audio'].get('artist')}")
    elif v.get("music"):
        lines.append(f"🎵 BGM: {v['music']}")
    if v.get("meme"):
        lines.append(f"😂 Meme: {v['meme']}")
    if v.get("poll"):
        lines.append("📊 Poll: " + " / ".join(v["poll"]))
    if yt and r["title"]:
        lines.append("YouTube title: " + actions.short(r["title"], 70))
    done = edits.describe(edits.current(r))
    if done:
        lines.append("Your changes: " + ", ".join(done))
    d = edits.draft(ctx, rid)
    if d:
        lines.append("⏳ Not applied yet: " + edits.describe_ops(d))
    if r["status"] == "posted":
        if not yt:
            return ("\n".join(lines + ["", "Already posted on Instagram: the video and caption can't be changed any more."]),
                    [[("🏠 Menu", "v:home")]])
        return ("\n".join(lines + ["", "Posted on YouTube: you can still change the title and description."]),
                [[("▶️ YouTube title", f"et:{rid}"), ("📝 Description", f"ec:{rid}")], [("🏠 Menu", "v:home")]])
    lines += ["", "👇 Tap below, OR just type / send a voice note, e.g. \"hook funny karo\", \"2 sec pehle se shuru "
                  "karo\", \"music hatao\", \"thumbnail badlo\"."]
    b = [[("💡 3 hook ideas", f"hi:{rid}"), ("✏️ My heading", f"hd:{rid}")],
         [("🖼 Pick cover", f"cv:{rid}"), ("📷 My cover photo", f"cp:{rid}")],
         [("📝 Caption", f"ec:{rid}"), ("#️⃣ Hashtags", f"eh:{rid}")] + ([("▶️ YT title", f"et:{rid}")] if yt else []),
         [("⏪ Start 2s earlier", f"ev:{rid}:ts:-2"), ("Start 2s later ⏩", f"ev:{rid}:ts:2")],
         [("⏪ End 2s earlier", f"ev:{rid}:te:-2"), ("End 2s later ⏩", f"ev:{rid}:te:2")],
         [("🎵 Music on/off", f"ev:{rid}:mu:t"), ("🔁 Other music", f"ev:{rid}:mu:c")],
         [("🔤 Bigger text", f"ev:{rid}:cs:up"), ("🔡 Smaller text", f"ev:{rid}:cs:dn")],
         [("🎙 My voice on/off", f"ev:{rid}:vi:t"), ("🎨 Other colour", f"ev:{rid}:lk:n")],
         [("😂 Meme on/off", f"ev:{rid}:mm:t")] + ([] if yt else [("🎶 Insta song", f"sg:{rid}"), ("📊 Poll", f"ep:{rid}")])]
    if d:
        b.append([(f"🎬 Re-edit now ({len(d)})", f"ea:{rid}"), ("🗑 Undo", f"ex:{rid}")])
    b.append([("✅ Done", "v:home")])
    return "\n".join(lines), b


MANUAL = [("tg2fa", "Telegram 2-step password (Settings > Privacy)"),
          ("win", "Windows login password + Device encryption / BitLocker"),
          ("cron2fa", "cron-job.org strong password + 2-step login"),
          ("gpub", "Google app published to Production (YouTube login lasts)"),
          ("active", "Windows Update active hours = your night hours"),
          ("meta2fa", "Facebook 2-step login on")]


def view_setup(ctx):
    """What's done and what's left, automatic checks + things only you can do (tap to mark done)."""
    import os
    from .stages import channels, prestage
    from . import creators, settings as st_
    ig = [a for a in ctx.cfg.get("accounts", []) if a.get("platform") == "instagram"]
    yt = [a for a in ctx.cfg.get("accounts", []) if a.get("platform") == "youtube"]
    blocked = ctx.db.execute("SELECT 1 FROM posts WHERE error LIKE '%API access blocked%' AND id > "
                             "COALESCE((SELECT MAX(id) FROM posts WHERE status='posted' AND remote_id NOT LIKE 'dry-%'),0)"
                             ).fetchone()
    watched = channels.listed(ctx)
    proofs = sum(1 for c in watched if creators.listed(ctx).get(c["id"], {}).get("proof"))
    auto = [
        (any(st_.connected(ctx, a) for a in ig) and not blocked,
         "Instagram posting works" + (" (Meta block: developers.facebook.com → Alerts)" if blocked else "")),
        (any(st_.connected(ctx, a) for a in yt), "YouTube connected (/youtube, works from the phone)"),
        (prestage.enabled(ctx), "Cloud posting while the laptop is off (GO.bat step 8)"),
        (os.environ.get("HEALTHCHECK_URL", "").startswith("http"), "Dead-man alarm (healthchecks.io URL in .env)"),
        (bool(watched) and proofs == len(watched), f"Permission proof for watched creators ({proofs}/{len(watched)})"),
        (st_.pin_set(ctx), "PIN for risky actions (/setpin)"),
        (not ctx.dry_run, "LIVE mode (not test mode)"),
    ]
    lines = ["✅ Setup checklist", ""]
    lines += [f"{'✅' if ok else '⬜'} {t}" for ok, t in auto]
    lines.append("")
    lines.append("Only you can do these (tap when done):")
    b = []
    for k, t in MANUAL:
        done = db.kv_get(ctx.db, f"done:{k}") == "1"
        lines.append(f"{'✅' if done else '⬜'} {t}")
        b.append([(("✅ " if done else "⬜ ") + t[:38], f"dn:{k}")])
    b.append([("🤝 Creators", "v:creators"), ("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_creators(ctx):
    from . import creators
    from .stages import channels
    items = channels.listed(ctx)
    if not items:
        return ("🤝 No creators yet. /watch <channel link> first, then add their permission screenshot here.",
                [[("🏠 Menu", "v:home")]])
    lines, b = ["🤝 Creators you clip (keep a screenshot of their permission)"], []
    for c in items:
        lines.append(f"• {c['name']}: {creators.status(ctx, c['id'])}")
        b.append([(f"📎 Proof: {actions.short(c['name'], 16)}", f"pf:{c['id']}"),
                  ("🧹 Remove all", f"cf:purge:{c['id']}")])
    b.append([("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def view_voice(ctx):
    from . import voicelines
    files = voicelines.listed(ctx)
    on = voicelines.enabled(ctx)
    if not files:
        return ("🎙 No voice lines yet. Send me a voice note (1-3 s, e.g. \"Bhai ye dekho kya hua!\") and new "
                "reels start with your voice. It makes them count as original.", [[("🏠 Menu", "v:home")]])
    lines = [f"🎙 Your voice lines ({'ON' if on else 'OFF'}, rotating):"] + [f"• {p.name}" for p in files]
    b = [[(f"🗑 {p.name}", f"vd:{p.name}")] for p in files[:8]]
    b.append([("⚙️ Settings", "v:settings"), ("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def words_cmd(ctx, args: list[str]) -> str:
    from . import settings as st_
    extra = json.loads(db.kv_get(ctx.db, "game_words") or "[]")
    if len(args) >= 2 and args[0] in ("add", "remove"):
        w = " ".join(args[1:]).strip()
        extra = [x for x in extra if x.lower() != w.lower()] + ([w] if args[0] == "add" else [])
        db.kv_set(ctx.db, "game_words", json.dumps(extra))
    return ("🔤 Names captions and Gemini always spell right:\n" + ", ".join(st_.game_words(ctx)) +
            "\n\n/words add <name> · /words remove <name>")


LQ_NOTE = {"hd": "~2-3 GB/h", "720p": "~1-1.5 GB/h", "saver": "~0.3 GB/h, HD later"}


def view_watching(ctx):
    from .stages import channels
    items = channels.listed(ctx)
    if not items:
        return ("📺 Not watching any channel yet.\nSend /watch <channel link> and new videos, replays and live "
                "streams from it get reels automatically.", [[("🏠 Menu", "v:home")]])
    lines = ["📺 Channels I watch (new videos, replays and live streams get reels automatically)"]
    b = []
    for c in items:
        lines.append(f"• {c['name']} · rights: {c.get('rights', 'permission')}")
        b.append([(f"🗑 Stop watching {actions.short(c['name'], 22)}", f"uw:{c['id']}")])
    b.append([("🏠 Menu", "v:home")])
    return "\n".join(lines), b


def _bleep_default(ctx) -> str:
    from .v2 import cfg as v2cfg
    try:
        return v2cfg(ctx)["fx"].get("bleep", "off")
    except Exception:
        return "off"


def change_setting(ctx, arg: str) -> str:
    key, _, acc_id = arg.partition(":")
    acc = next((a for a in ctx.cfg.get("accounts", []) if a["id"] == acc_id), None)
    if key == "pause":
        return set_paused(ctx, not settings.paused(ctx))
    if key == "approval":
        on = not settings.approval_on(ctx)
        db.kv_set(ctx.db, "approval_mode", "on" if on else "off")
        return "Approval ON" if on else "Approval OFF"
    if key == "auto":
        h = settings.cycle(settings.AUTO_HOURS, int(settings.auto_approve_hours(ctx)))
        db.kv_set(ctx.db, "auto_approve_hours", str(h))
        return f"Auto-approve after {h}h" if h else "Auto-approve off"
    if key in ("t-", "t+") and acc:
        t = max(1, min(25, settings.daily_target(ctx, acc) + (1 if key == "t+" else -1)))
        db.kv_set(ctx.db, f"daily_target:{acc['id']}", str(t))
        return f"{acc['id']}: {t}/day"
    if key == "sty" and acc:
        from .stages.render import edit_style
        prof = next(iter(ctx.cfg.get("profiles", {}).values()), {})
        nxt = settings.cycle(settings.STYLES, edit_style(ctx, acc, prof)[0])
        db.kv_set(ctx.db, f"edit_style:{acc['id']}", nxt)
        return f"Style {nxt} (new reels)"
    if key == "alon":
        on = not settings.auto_long_on(ctx)
        db.kv_set(ctx.db, "auto_long", "on" if on else "off")
        return f"Auto long videos {'ON' if on else 'OFF'}"
    if key == "smode":
        nxt = "fast" if settings.stream_mode(ctx) == "max" else "max"
        db.kv_set(ctx.db, "stream_mode", nxt)
        return "⚡ Fast: hottest parts only (new streams)" if nxt == "fast" else "Max reels (new streams)"
    if key == "info":
        on = not settings.info_daily_on(ctx)
        db.kv_set(ctx.db, "info_daily", "on" if on else "off")
        return f"Daily info post {'ON' if on else 'OFF'}"
    if key == "alvo":
        nxt = "me" if settings.auto_long_voice(ctx) == "ai" else "ai"
        db.kv_set(ctx.db, "auto_long_voice", nxt)
        return "Voice: AI" if nxt == "ai" else "Voice: mine"
    if key == "mus":
        nxt = settings.cycle(list(settings.MUSIC_MODES), settings.music_mode(ctx))
        db.kv_set(ctx.db, "music_mode", nxt)
        return {"instagram": "🎶 Instagram songs", "bgm": "🎵 Your BGM only", "off": "🔇 Game sound only"}[nxt]
    if key == "mem":
        on = not settings.memes_on(ctx)
        db.kv_set(ctx.db, "memes", "on" if on else "off")
        return f"Memes {'ON' if on else 'OFF'}"
    if key == "pol":
        nxt = settings.cycle(["auto", "prompt", "off"], settings.poll_mode(ctx))
        db.kv_set(ctx.db, "poll_mode", nxt)
        return f"Polls: {nxt}"
    if key == "igau":
        db.kv_set(ctx.db, "ig_audio_off", "")
        return "Instagram songs: trying again"
    if key in ("voice", "rot", "ref"):
        k = {"voice": "voice_intro", "rot": "rotate_style", "ref": "auto_refill"}[key]
        on = (db.kv_get(ctx.db, k) or "on") != "on"
        db.kv_set(ctx.db, k, "on" if on else "off")
        return f"{'ON' if on else 'OFF'}"
    if key == "tri":
        nxt = settings.cycle([0, 1, 2], settings.trials_per_day(ctx))
        db.kv_set(ctx.db, "trials_per_day", str(nxt))
        return f"Trial reels per day: {nxt}"
    if key == "spo":
        nxt = settings.cycle(["hold", "label", "off"], settings.spoiler_policy(ctx))
        db.kv_set(ctx.db, "spoiler", nxt)
        return {"hold": "Spoilers wait 7 days", "label": "Spoilers get a ⚠️ label", "off": "No spoiler rule"}[nxt]
    if key == "lq":
        from .stages.live import live_quality
        nxt = settings.cycle(["720p", "hd", "saver"], live_quality(ctx))
        db.kv_set(ctx.db, "live_quality", nxt)
        return f"Live recording: {nxt} ({LQ_NOTE[nxt]}), from the next stream"
    if key == "warmup":
        on = not settings.warmup_on(ctx)
        db.kv_set(ctx.db, "warmup", "on" if on else "off")
        return "Warm-up ON" if on else "Warm-up OFF"
    if key == "bleep":
        on = settings.bleep(ctx, _bleep_default(ctx)) != "strong"
        db.kv_set(ctx.db, "bleep", "strong" if on else "off")
        return "Beep ON (new reels)" if on else "Beep OFF"
    if key == "notify":
        on = not settings.notify_each_post(ctx)
        db.kv_set(ctx.db, "notify_each_post", "on" if on else "off")
        return "Post messages ON" if on else "Post messages OFF"
    if key == "rights":
        nxt = settings.cycle(list(actions.RIGHTS_LABEL), settings.default_rights(ctx))
        db.kv_set(ctx.db, "default_rights", nxt)
        return actions.RIGHTS_LABEL[nxt]
    return " "


def set_paused(ctx, pause: bool) -> str:
    db.kv_set(ctx.db, "publishing_paused", "1" if pause else "0")
    if pause:
        from .stages import prestage
        n = prestage.unstage_all(ctx)
        return "⏸ Posting paused" + (f" ({n} cloud timers cancelled)" if n else "") + ". Nothing is lost."
    return "▶️ Posting resumed"


def retry_all(ctx) -> str:
    from .stages import selfheal
    n = selfheal.requeue_failed_posts(ctx, only_network=False, hours=24 * 7)
    gone = selfheal.clear_dead_posts(ctx)
    r, d = selfheal.heal_renders(ctx)
    return (f"🔁 {n} failed posts back in the queue, {r} edits retrying, {d} videos downloading again. "
            "They go out at the next free slots." +
            (f"\n🧹 {gone} old failed post(s) cleared: their video was already deleted from the laptop." if gone else ""))


def send_preview(ctx, rid: int) -> None:
    from pathlib import Path
    r = ctx.db.execute("SELECT * FROM renders WHERE id=?", (rid,)).fetchone()
    if not r or not r["path"] or not Path(r["path"]).exists():
        telegram.send(f"Video for #{rid} is not on the laptop any more")
        return
    if r["status"] == "awaiting_approval":
        approvals.send_card(ctx, r)
        return
    telegram.send_video(approvals.phone_copy(Path(r["path"])), caption=approvals.card_caption(ctx, r),
                        buttons=[[("⚡ Post now", f"pn:{rid}"), ("❌ Remove", f"rj:{rid}")],
                                 [("✏️ Heading", f"hd:{rid}"), ("🎨 Colour", f"lk:{rid}")],
                                 [("🛠 Edit: cover, trim, music, words…", f"ed:{rid}")]])


def errors_text(ctx) -> str:
    out = ["🧯 Recent problems"]
    for t, q in (("post", "SELECT id, account_id, error FROM posts WHERE error IS NOT NULL ORDER BY id DESC LIMIT 5"),
                 ("edit", "SELECT id, account_id, error FROM renders WHERE error IS NOT NULL ORDER BY id DESC LIMIT 5"),
                 ("video", "SELECT id, video_id, error FROM sources WHERE status='failed' ORDER BY id DESC LIMIT 3")):
        for r in ctx.db.execute(q).fetchall():
            out.append(f"{t} #{r[0]} {r[1]}: {(r[2] or '')[:160]}")
    runs = ctx.db.execute("SELECT stage, error FROM runs WHERE status='error' ORDER BY id DESC LIMIT 3").fetchall()
    out += [f"step {r['stage']}: {(r['error'] or '')[:160]}" for r in runs]
    return "\n".join(out) if len(out) > 1 else "✅ No recent errors"


__all__ = ["Bot", "status_text", "COMMANDS"]
