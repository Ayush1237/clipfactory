"""Voice-synced caption words for ONE finished clip.

Old bug: Gemini rewrote sentences into Hinglish with guessed start/end times and the words were spread evenly over
the sentence, so captions crawled behind the voice. Now: the clip's own audio is transcribed (short audio = accurate
word timestamps), each word keeps its real time, and Hinglish spelling is fixed word-by-word (1:1, timing untouched)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from ..render.captions import DEVANAGARI, translit
from ..services import ffmpeg

_MODELS: dict[str, object] = {}
_FAILED: dict[str, float] = {}


class CaptionModelUnavailable(RuntimeError):
    """No speech model could be loaded (not downloaded yet / offline). The render is retried later by self-heal
    instead of posting a reel without captions."""


def _load(name: str):
    import time
    if time.time() - _FAILED.get(name, 0) < 1200:
        raise RuntimeError("failed recently")
    if name not in _MODELS:
        from faster_whisper import WhisperModel
        _MODELS[name] = WhisperModel(name, device="cpu", compute_type="int8")
    return _MODELS[name]


def model_chain(ccfg: dict, base_model: str | None) -> list[str]:
    chain = [ccfg.get("clip_model")] + list(ccfg.get("fallback_models") or []) + [base_model or "small"]
    seen, out = set(), []
    for m in chain:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def transcribe(media: Path, work: Path, lang: str | None, ccfg: dict, base_model: str | None, log=None) -> list[dict]:
    """[{w, s, e}] in the clip's own timeline."""
    try:
        import faster_whisper  # noqa: F401
    except ImportError:
        if log:
            log.warning("faster-whisper missing: no captions")
        return []
    wav = ffmpeg.extract_audio(media, work / f"{Path(media).stem}_cap.wav")
    words: list[dict] = []
    loaded = False
    try:
        for name in model_chain(ccfg, base_model):
            try:
                model = _load(name)
            except Exception as e:  # model not downloadable / unknown name -> next
                import time
                if "failed recently" not in str(e):
                    _FAILED[name] = time.time()
                    if log:
                        log.warning("caption model %s unavailable: %s", name, str(e)[:200])
                continue
            loaded = True
            segs, _ = model.transcribe(str(wav), language=lang, word_timestamps=True, vad_filter=True,
                                       vad_parameters={"min_silence_duration_ms": 300}, beam_size=5,
                                       condition_on_previous_text=False,
                                       initial_prompt=ccfg.get("initial_prompt") or None)
            for s in segs:
                for w in s.words or []:
                    t = w.word.strip()
                    if t:
                        words.append({"w": t, "s": float(w.start), "e": float(w.end), "p": float(w.probability)})
            break
        if not loaded and ccfg.get("require_model", True):
            raise CaptionModelUnavailable("no caption model could be loaded (first download needs internet)")
        if ccfg.get("align") == "whisperx" and words:
            words = _whisperx_align(wav, words, lang or "hi", log) or words
    finally:
        wav.unlink(missing_ok=True)
    return words


def _whisperx_align(wav: Path, words: list[dict], lang: str, log=None) -> list[dict] | None:
    """Optional forced alignment (pip install whisperx). Keeps the same words, fixes their times."""
    try:
        import whisperx
    except ImportError:
        return None
    try:
        audio = whisperx.load_audio(str(wav))
        model, meta = whisperx.load_align_model(language_code=lang, device="cpu")
        seg = [{"start": words[0]["s"], "end": words[-1]["e"], "text": " ".join(w["w"] for w in words)}]
        res = whisperx.align(seg, model, meta, audio, "cpu", return_char_alignments=False)
        aligned = [w for s in res.get("segments", []) for w in s.get("words", [])]
        if len(aligned) != len(words):
            return None
        out = []
        for w, a in zip(words, aligned):
            out.append({**w, "s": float(a.get("start", w["s"])), "e": float(a.get("end", w["e"]))})
        return out
    except Exception as e:
        if log:
            log.warning("whisperx align failed: %s", str(e)[:200])
        return None


def romanize(words: list[dict], llm_fn=None) -> list[dict]:
    """Devanagari -> Roman Hinglish, word by word. llm_fn(list[str]) -> list[str] same length (optional)."""
    toks = [w["w"] for w in words]
    if not any(DEVANAGARI.search(t) for t in toks):
        return words
    fixed = None
    if llm_fn:
        try:
            fixed = llm_fn(toks)
        except Exception:
            fixed = None
        if not isinstance(fixed, list) or len(fixed) != len(toks) or not all(isinstance(x, str) for x in fixed):
            fixed = None
    out = []
    for i, w in enumerate(words):
        t = (fixed[i].strip() if fixed and fixed[i].strip() else translit(w["w"])) if DEVANAGARI.search(w["w"]) \
            else w["w"]
        out.append({**w, "w": t})
    return out


ROMANIZE_PROMPT = """Convert each item of this Hindi/Hinglish word list (spoken in a gaming video) to how Indian
creators WRITE Hinglish in Roman script (e.g. "भाई"->"bhai", "क्या"->"kya", "मिशन"->"mission", "पुलिस"->"police").
English loanwords in Devanagari -> normal English spelling. Keep words already in Roman script unchanged.
Return a JSON array of EXACTLY {n} strings, same order, one per input item, no merging or splitting.
Input: {items}"""


def gemini_romanizer(gem):
    def fn(toks: list[str]) -> list[str] | None:
        out = gem.text_json(ROMANIZE_PROMPT.format(n=len(toks), items=json.dumps(toks, ensure_ascii=False)),
                            service="gemini_text")
        if isinstance(out, dict):
            out = next((v for v in out.values() if isinstance(v, list)), None)
        return out
    return fn


def tidy(words: list[dict], dur: float, lead: float = 0.05, max_word: float = 0.9,
         skip: list[tuple[float, float]] | None = None) -> list[dict]:
    """Sort, de-overlap, show each word slightly early, never let one linger; drop words inside `skip` windows."""
    ws = sorted((w for w in words if w["e"] > w["s"] - 0.01), key=lambda w: w["s"])
    if skip:
        ws = [w for w in ws if not any(a - 0.05 <= w["s"] < b for a, b in skip)]
    out = []
    for i, w in enumerate(ws):
        s = max(0.0, w["s"] - lead)
        nxt = ws[i + 1]["s"] - lead if i + 1 < len(ws) else dur
        e = min(w["e"], nxt, s + max_word, dur)
        if e - s < 0.08:
            e = min(s + 0.08, dur)
        if s >= dur:
            break
        txt = re.sub(r"\s+", " ", w["w"]).strip()
        if txt:
            out.append({"w": txt, "s": round(s, 3), "e": round(e, 3)})
    return out
