"""Sound effects synthesised in code (numpy) -> 100% copyright-free, no downloads.

whoosh, swoosh, impact, boom, bass_drop, riser, pop, ding, glitch, scratch, tick.
Files are written once to assets/sfx/*.wav (44.1 kHz stereo). Drop your own .wav with the same name to replace one."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100
NAMES = ("whoosh", "swoosh", "impact", "boom", "bass_drop", "riser", "pop", "ding", "glitch", "scratch", "tick")


def _t(sec: float) -> np.ndarray:
    return np.arange(int(sec * SR)) / SR


def _lowpass(x: np.ndarray, fc: np.ndarray) -> np.ndarray:
    a = 1.0 - np.exp(-2 * np.pi * np.clip(fc, 20, SR / 2.2) / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):
        acc += a[i] * (x[i] - acc)
        y[i] = acc
    return y


def _bandsweep(sec: float, f0: float, f1: float, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = _t(sec)
    noise = rng.standard_normal(len(t))
    fc = f0 * (f1 / f0) ** (np.sin(np.pi * t / sec) ** 1.5)    # up then back down
    lo = _lowpass(noise, fc)
    hi = _lowpass(noise, fc * 0.35)
    return lo - hi


def _env(n: int, attack: float, release: float) -> np.ndarray:
    t = np.arange(n) / SR
    a = np.clip(t / max(attack, 1e-4), 0, 1)
    r = np.exp(-np.maximum(t - attack, 0) / max(release, 1e-4))
    return a * r


def _stereo(mono: np.ndarray, pan_from: float = 0.0, pan_to: float = 0.0) -> np.ndarray:
    p = np.linspace(pan_from, pan_to, len(mono))
    left = mono * np.sqrt((1 - p) / 2)
    right = mono * np.sqrt((1 + p) / 2)
    return np.stack([left, right], axis=1)


def synth(name: str) -> np.ndarray:
    if name == "whoosh":
        sec = 0.55
        x = _bandsweep(sec, 300, 6000, 1) * np.sin(np.pi * _t(sec) / sec) ** 2
        return _stereo(x, -0.8, 0.8)
    if name == "swoosh":
        sec = 0.28
        x = _bandsweep(sec, 800, 9000, 2) * np.sin(np.pi * _t(sec) / sec) ** 2
        return _stereo(x, 0.6, -0.6)
    if name in ("impact", "boom"):
        sec = 0.6 if name == "impact" else 1.3
        t = _t(sec)
        f = 45 + (130 if name == "impact" else 90) * np.exp(-t * 18)
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(len(t), 0.002, 0.16 if name == "impact" else 0.45)
        click = np.random.default_rng(3).standard_normal(len(t)) * _env(len(t), 0.0005, 0.012)
        x = np.tanh(2.2 * (body + 0.6 * click))
        return _stereo(x)
    if name == "bass_drop":
        sec = 1.1
        t = _t(sec)
        f = 35 + 85 * np.exp(-t * 3.5)
        x = np.tanh(1.8 * np.sin(2 * np.pi * np.cumsum(f) / SR)) * _env(len(t), 0.01, 0.5)
        return _stereo(x)
    if name == "riser":
        sec = 1.5
        t = _t(sec)
        f = 200 * (6 ** (t / sec))
        saw = 2 * ((np.cumsum(f) / SR) % 1.0) - 1
        noise = _bandsweep(sec, 500, 8000, 4)
        amp = (t / sec) ** 2
        x = (0.35 * saw + 0.65 * noise) * amp
        x[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
        return _stereo(x, -0.3, 0.3)
    if name == "pop":
        sec = 0.14
        t = _t(sec)
        f = 300 + 700 * np.exp(-t * 40)
        return _stereo(np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(len(t), 0.001, 0.035))
    if name == "ding":
        sec = 0.9
        t = _t(sec)
        x = sum(a * np.sin(2 * np.pi * f * t) for f, a in ((1568, 1.0), (2349, 0.25), (3136, 0.3)))
        return _stereo(x * _env(len(t), 0.002, 0.22))
    if name == "glitch":
        sec = 0.32
        rng = np.random.default_rng(5)
        n = int(sec * SR)
        x = np.zeros(n)
        pos = 0
        while pos < n:
            ln = int(rng.uniform(0.012, 0.05) * SR)
            kind = rng.integers(3)
            seg = np.arange(min(ln, n - pos))
            if kind == 0:
                x[pos:pos + len(seg)] = np.sign(np.sin(2 * np.pi * rng.uniform(200, 1800) * seg / SR))
            elif kind == 1:
                hold = rng.integers(4, 40)
                x[pos:pos + len(seg)] = np.repeat(rng.standard_normal(len(seg) // hold + 1), hold)[: len(seg)]
            pos += ln + int(rng.uniform(0, 0.02) * SR)
        return _stereo(0.6 * x * _env(n, 0.001, 0.2))
    if name == "scratch":
        sec = 0.45
        t = _t(sec)
        rate = 1 + 0.9 * np.sin(2 * np.pi * 7 * t)
        fc = 900 + 2500 * np.abs(np.sin(2 * np.pi * 3.5 * t))
        x = _lowpass(np.random.default_rng(6).standard_normal(len(t)) * rate, fc)
        return _stereo(x * _env(len(t), 0.005, 0.25))
    if name == "tick":
        sec = 0.06
        t = _t(sec)
        return _stereo(np.sin(2 * np.pi * 2200 * t) * _env(len(t), 0.0005, 0.012))
    raise KeyError(name)


def _write(path: Path, data: np.ndarray) -> None:
    peak = float(np.max(np.abs(data))) or 1.0
    pcm = (data / peak * 0.89 * 32767).astype("<i2")      # -1 dBFS peak
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def ensure(sfx_dir: Path) -> dict[str, Path]:
    """Create missing SFX files; returns name -> path."""
    out = {}
    for n in NAMES:
        p = Path(sfx_dir) / f"{n}.wav"
        if not p.exists():
            _write(p, synth(n))
        out[n] = p
    return out


PRIORITY = {"peak": 0, "teaser_end": 1, "joins_exact": 2, "joins": 2, "start": 3, "pre_peak_riser": 4,
            "punches": 5, "outro": 6}


def plan(spec: list[tuple[str, str]], ev: dict, dur: float, max_events: int = 10) -> list[tuple[str, float]]:
    """spec = [(sfx_name, anchor)], anchor in start|peak|punches|joins|teaser_end|end_minus_riser|outro.
    ev = {"peak": t|None, "punches": [...], "joins": [...], "teaser_end": t|None, "outro": t|None}.
    Returns sorted [(name, time)] with collisions (<0.25 s apart) removed."""
    out: list[tuple[str, float]] = []
    for name, anchor in spec:
        if anchor == "start":
            ts = [0.0]
        elif anchor == "peak":
            ts = [ev["peak"]] if ev.get("peak") is not None else []
        elif anchor == "punches":
            ts = list(ev.get("punches") or [])
        elif anchor == "joins":
            ts = [max(0.0, j - 0.25) for j in ev.get("joins") or []]
        elif anchor == "joins_exact":
            ts = list(ev.get("joins") or [])
        elif anchor == "teaser_end":
            ts = [max(0.0, ev["teaser_end"] - 0.3)] if ev.get("teaser_end") else []
        elif anchor == "pre_peak_riser":
            ts = [ev["peak"] - 1.5] if ev.get("peak") is not None and ev["peak"] > 2.5 else []
        elif anchor == "outro":
            ts = [ev["outro"]] if ev.get("outro") is not None else []
        else:
            ts = []
        out += [(name, round(t, 3), PRIORITY.get(anchor, 9)) for t in ts if 0 <= t < dur - 0.2]
    out.sort(key=lambda x: (x[2], x[1]))      # peak sounds win collisions, then teaser/joins, then the rest
    kept: list[tuple[str, float]] = []
    for n, t, _ in out:
        if len(kept) >= max_events:
            break
        if all(abs(t - k[1]) >= 0.25 or "tick" in (n, k[0]) for k in kept):
            kept.append((n, t))
    return sorted(kept, key=lambda x: x[1])
