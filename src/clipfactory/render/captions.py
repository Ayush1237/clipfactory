"""Word-by-word animated captions as an ASS file + hook / credit / CTA overlays.
Handles English, Hindi (Devanagari) and Hinglish (Roman Hindi)."""
from __future__ import annotations

import re

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
PUNCT_END = re.compile(r"[.!?,;:।]$")


def _t(sec: float) -> str:
    sec = max(0.0, sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


CAP_X = 520  # a little left of centre: Instagram's like/comment/share column covers the right edge
_KEEP = set("‘’“”…–—•")


def renderable(s: str) -> str:
    """Only characters our Montserrat font can draw. Emoji / Devanagari / CJK would show as empty boxes."""
    out = "".join(ch if (ord(ch) < 0x250 or ch in _KEEP) else " " for ch in (s or ""))
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def _esc(s: str) -> str:
    return renderable(s.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " "))


def inline_color(ass_color: str) -> str:
    """'&H0000E5FF' (AABBGGRR) -> '&H00E5FF&' for inline \\c tags."""
    hexs = re.sub(r"[^0-9A-Fa-f]", "", ass_color.replace("&H", ""))
    return f"&H{hexs[-6:].upper()}&"


def translit(word: str) -> str:
    """Devanagari word -> readable Roman Hinglish (fallback when the LLM didn't provide lines)."""
    if not DEVANAGARI.search(word):
        return word
    try:
        from indic_transliteration import sanscript
        s = sanscript.transliterate(word, sanscript.DEVANAGARI, sanscript.ITRANS)
    except Exception:
        return word
    drop_schwa = len(s) > 3 and re.search(r"[bcdfghjklmnpqrstvwxyzDNT]a$", s) is not None
    if drop_schwa:
        s = s[:-1]
    for a, b in [("RRi", "ri"), ("~N", "n"), ("~n", "n"), (".n", "n"), (".N", "n"), (".h", ""), (".D", "d"),
                 ("M", "n"), ("H", "h"), ("Ch", "chh"), ("x", "ksh"), ("GY", "gy"), ("A", "aa"), ("I", "ee"),
                 ("U", "oo"), ("^", ""), ("~", ""), (".", "")]:
        s = s.replace(a, b)
    s = s.lower()
    s = re.sub(r"aaee$", "ai", s)
    s = re.sub(r"aa$", "a", s)
    s = re.sub(r"ee$", "i", s)
    s = re.sub(r"oo$", "u", s)
    return s


def words_from_lines(lines: list[dict], start: float, end: float) -> list[dict]:
    out = []
    for ln in lines:
        s, e = float(ln.get("s", 0)), float(ln.get("e", 0))
        toks = (ln.get("text") or "").split()
        if not toks or e <= start or s >= end or e <= s:
            continue
        total = sum(len(t) for t in toks)
        t = s
        for tok in toks:
            d = (e - s) * len(tok) / total
            if t + d > start and t < end:
                out.append({"w": tok, "s": max(t, start) - start, "e": min(t + d, end) - start})
            t += d
    return out


def words_for_clip(transcript: dict, start: float, end: float, features: dict, caption_lang: str,
                   lang: str | None) -> list[dict]:
    if caption_lang == "none":
        return []
    # Every word keeps its real spoken time (the old "hinglish_lines" path spread AI-guessed sentence times evenly
    # over the words, which made captions crawl behind the voice). Hindi words are transliterated in place.
    words = []
    for seg in transcript.get("segments", []):
        if seg["end"] < start or seg["start"] > end:
            continue
        for w in seg.get("words") or []:
            if w["e"] <= start or w["s"] >= end:
                continue
            txt = w["w"]
            if lang == "hi" and caption_lang in ("hinglish", "english"):
                txt = translit(txt)
            words.append({"w": txt, "s": max(w["s"], start) - start, "e": min(w["e"], end) - start})
    return words


def chunk(words: list[dict], max_words: int = 3, max_chars: int = 18) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        if cur and (len(cur) >= max_words or sum(len(x["w"]) + 1 for x in cur) + len(w["w"]) > max_chars
                    or w["s"] - cur[-1]["e"] > 0.6 or PUNCT_END.search(cur[-1]["w"])):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


def wrap(text: str, width: int = 20) -> str:
    lines, cur = [], ""
    for tok in text.split():
        if cur and len(cur) + 1 + len(tok) > width:
            lines.append(cur)
            cur = tok
        else:
            cur = f"{cur} {tok}".strip()
    lines.append(cur)
    return r"\N".join(lines[:3])


PALETTE = ["&H0033FF66", "&H0000E5FF", "&H00FFEE33", "&H003C3CFF", "&H00FF66FF"]  # green, yellow, cyan, red, pink
_STOP = {"the", "a", "an", "is", "in", "to", "my", "of", "and", "i", "it", "this", "that", "bro", "yeh", "hai",
         "ka", "ki", "ke", "me", "mein", "the", "so", "on", "for", "you", "be", "was", "are"}


def pick_emphasis(words: list[dict], given: list[str] | None, keywords: list[str] | None) -> set[str]:
    """Words to colour-pop: LLM-chosen, profile keywords, names/numbers, shouted words."""
    norm = lambda s: re.sub(r"[^\w]", "", s.lower())  # noqa: E731
    out = {norm(w) for g in (given or []) for w in g.split()}
    kws = {norm(k) for kw in (keywords or []) for k in kw.split() if len(k) > 2}
    for w in words:
        n = norm(w["w"])
        if not n or n in _STOP:
            continue
        if n in kws or w["w"].rstrip().endswith("!") or n.isdigit() or (w["w"][:1].isupper() and len(n) > 3):
            out.add(n)
    return out


def _reveal_events(words, dur, y, uppercase, emphasis, palette, glow, max_words) -> list[str]:
    norm = lambda s: re.sub(r"[^\w]", "", s.lower())  # noqa: E731
    ev = []
    chunks = chunk(words, max_words=max_words, max_chars=32)
    for ci, ch in enumerate(chunks):
        next_start = chunks[ci + 1][0]["s"] if ci + 1 < len(chunks) else dur
        col = inline_color(palette[ci % len(palette)])
        toks = [(_esc(w["w"]).upper() if uppercase else _esc(w["w"]), norm(w["w"]) in emphasis) for w in ch]
        # second line when long: split roughly in half so the phrase builds over two lines
        brk, run = None, 0
        for j, (t, _) in enumerate(toks):  # fill line 1 up to ~18 chars, then continue on line 2
            run += len(t) + (1 if j else 0)
            if run > 18 and j > 0:
                brk = j
                break
        chunk_end = min(dur, ch[-1]["e"] + 0.35, next_start)
        for i, w in enumerate(ch):
            s, e = w["s"], (ch[i + 1]["s"] if i + 1 < len(ch) else chunk_end)
            if e - s < 0.04:
                continue
            parts_fg, parts_glow = [], []
            for j, (t, emph) in enumerate(toks[: i + 1]):
                sep = r"\N" if brk is not None and j == brk else (" " if j else "")
                pop = r"\fscx118\fscy118\t(0,100,\fscx100\fscy100)" if j == i else ""
                if emph:
                    parts_fg.append(f"{sep}{{\\c{col}{pop}}}{t}{{\\c&HFFFFFF&\\fscx100\\fscy100}}")
                    parts_glow.append(f"{sep}{{\\1a&HFF&\\3c{col}\\3a&H30&{pop}}}{t}{{\\fscx100\\fscy100}}")
                else:
                    parts_fg.append(f"{sep}{{{pop}}}{t}{{\\fscx100\\fscy100}}" if pop else f"{sep}{t}")
                    parts_glow.append(f"{sep}{{\\1a&HFF&\\3a&HFF&{pop}}}{t}{{\\fscx100\\fscy100}}")
            pos = f"{{\\an5\\pos({CAP_X},{y})}}"
            if glow:
                ev.append(f"Dialogue: 0,{_t(s)},{_t(e)},Glow,,0,0,0,,{pos}{''.join(parts_glow)}")
            ev.append(f"Dialogue: 1,{_t(s)},{_t(e)},Cap,,0,0,0,,{pos}{''.join(parts_fg)}")
    return ev


def balanced(text: str, max_line: int = 22) -> str:
    """Split into two lines of similar length when too long for one (headline look)."""
    if len(text) <= max_line:
        return text
    toks = text.split()
    best, cut = 10**9, 1
    for i in range(1, len(toks)):
        a, b = " ".join(toks[:i]), " ".join(toks[i:])
        if max(len(a), len(b)) < best:
            best, cut = max(len(a), len(b)), i
    return " ".join(toks[:cut]) + r"\N" + " ".join(toks[cut:])


def build_ass(words: list[dict], dur: float, hook: str | None = None, credit: str | None = None,
              cta: str | None = None, font: str = "Montserrat", size: int = 80, highlight: str = "&H0000E5FF",
              uppercase: bool = True, y: int = 1250, max_words: int = 3, hook_secs: float = 2.6,
              mode: str = "highlight", emphasis: set[str] | None = None, palette: list[str] | None = None,
              glow: bool = False, outro: str | None = None, outro_secs: float = 1.8,
              headline: str | None = None, headline_y: int = 130, credit_y: int | None = None) -> str:
    hl = inline_color(highlight)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{font},{size},&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,6,2,5,70,190,0,1
Style: Hook,{font},70,&H00111111,&H000000FF,&H00FFFFFF,&H00FFFFFF,-1,0,0,0,100,100,0,0,3,16,0,8,80,80,250,1
Style: Credit,{font},32,&H40FFFFFF,&H000000FF,&H80000000,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,7,40,40,70,1
Style: CTA,{font},56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,1,2,60,60,330,1
Style: Glow,{font},{size},&HFF000000,&H000000FF,&H0033FF66,&HFF000000,-1,0,0,0,100,100,1,0,1,12,0,5,70,190,0,1
Style: Headline,{font},76,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,1,0,1,5,2,5,60,60,0,1
Style: Outro,{font},96,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,2,0,1,6,3,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ev = []
    if hook:
        h = _esc(hook)
        ev.append(f"Dialogue: 2,{_t(0)},{_t(min(hook_secs, dur))},Hook,,0,0,0,,{{\\fad(120,200)}}{wrap(h)}")
    if credit and headline:
        cy_ = credit_y if credit_y is not None else headline_y + 100
        ev.append(f"Dialogue: 1,{_t(0)},{_t(dur)},Credit,,0,0,0,,{{\\an5\\pos(540,{cy_})}}{_esc(credit)}")
    elif credit:
        ev.append(f"Dialogue: 1,{_t(0)},{_t(dur)},Credit,,0,0,0,,{_esc(credit)}")
    if headline:  # persistent top headline (the scroll-stopper), last word colour-popped
        hc = inline_color((palette or PALETTE)[1])
        wrapped = balanced(_esc(headline).upper(), 22)
        head_txt, _, last = wrapped.rpartition(" ")
        if len(last) <= 2 and " " in head_txt and not head_txt.endswith("\\N"):  # "GTA 6" -> colour both
            head_txt, _, prev = head_txt.rpartition(" ")
            last = f"{prev} {last}"
        txt = f"{head_txt} {{\\c{hc}}}{last}" if head_txt else wrapped
        end = max(0, dur - outro_secs) if outro and dur > 6 else dur
        ev.append(f"Dialogue: 2,{_t(0)},{_t(end)},Headline,,0,0,0,,{{\\an5\\pos(540,{headline_y})\\fad(150,0)}}{txt}")
    if outro and dur > 6:
        oc = inline_color((palette or PALETTE)[0])
        o0 = max(0, dur - outro_secs)
        txt = _esc(outro).upper()
        ev.append(f"Dialogue: 3,{_t(o0)},{_t(dur)},Outro,,0,0,0,,{{\\an5\\pos(540,960)\\fad(250,0)\\1a&HFF&\\3c{oc}"
                  f"\\bord16\\blur10\\fscx80\\fscy80\\t(0,300,\\fscx100\\fscy100)}}{txt}")
        ev.append(f"Dialogue: 4,{_t(o0)},{_t(dur)},Outro,,0,0,0,,{{\\an5\\pos(540,960)\\fad(250,0)\\c{oc}"
                  f"\\fscx80\\fscy80\\t(0,300,\\fscx100\\fscy100)}}{txt}")
        words = [w for w in words if w["s"] < o0]
    elif cta and dur > 6:
        ev.append(f"Dialogue: 1,{_t(dur - 1.4)},{_t(dur)},CTA,,0,0,0,,{{\\fad(150,0)}}{_esc(cta)}")
    if mode == "reveal":
        ev += _reveal_events(words, dur, y, uppercase, emphasis or set(), palette or PALETTE, glow, max_words)
        return head + "\n".join(ev) + "\n"
    hchunks = chunk(words, max_words=max_words)
    for hci, ch in enumerate(hchunks):
        next_start = hchunks[hci + 1][0]["s"] if hci + 1 < len(hchunks) else dur
        toks = [_esc(w["w"]).upper() if uppercase else _esc(w["w"]) for w in ch]
        chunk_end = min(dur, ch[-1]["e"] + 0.25, next_start)
        for i, w in enumerate(ch):
            s = w["s"]
            e = ch[i + 1]["s"] if i + 1 < len(ch) else chunk_end
            if e - s < 0.05:
                continue
            txt = " ".join(f"{{\\c{hl}}}{t}{{\\c&HFFFFFF&}}" if j == i else t for j, t in enumerate(toks))
            pop = r"{\fscx112\fscy112\t(0,90,\fscx100\fscy100)}" if i == 0 else ""
            ev.append(f"Dialogue: 0,{_t(s)},{_t(e)},Cap,,0,0,0,,{{\\an5\\pos({CAP_X},{y})}}{pop}{txt}")
    return head + "\n".join(ev) + "\n"
