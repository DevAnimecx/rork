"""Procedural score synthesis for Rork (NumPy only, zero samples/paid APIs).

The score is built in layers synced to the shot grid:
  * warm analog-style chord pads with slow movement
  * sub bass following the chord roots
  * a soft bell/pluck arpeggio on the eighth-note grid (with ping-pong echoes)
  * a filtered-noise + sine riser into the mid-point impact
  * sub impacts and airy tails on cut points
  * high shimmer for the second half

Everything is deterministic for a given (preset, seed, duration).
"""

from __future__ import annotations

import math
import wave
from pathlib import Path
from typing import Any

import numpy as np

from .util import RorkError, write_json

SCORE_PRESETS: dict[str, dict[str, Any]] = {
    "aurora_pulse": {
        "description": "Warm cinematic electronic pulse in D minor (i–VI–III–i).",
        "bpm": 120,
        "chords": [
            ["D2", "A2", "F3", "A3", "E4"],       # Dm(add9)
            ["Bb1", "F2", "D3", "A3", "D4"],      # Bbmaj7
            ["F2", "C3", "A3", "E4", "G4"],       # Fmaj9
            ["D2", "A2", "F3", "A3", "E4"],       # Dm(add9) resolve
        ],
        "densities": [0.5, 0.85, 1.0, 0.65],
        "arp_notes": [2, 3, 4],                # chord indices used by the arp
        "riser": [0.32, 0.50],                 # fractions of duration
        "impacts": [[0.0, 0.22], [0.5, 0.55], [0.75, 0.30]],
        "shimmer_from": 0.5,
    },
    "kinetic_drive": {
        "description": "Driving, brighter electronic bed (i–VI–III–VII in A minor).",
        "bpm": 128,
        "chords": [
            ["A1", "E2", "A2", "C4", "E4"],
            ["F1", "C2", "F2", "A3", "C4"],
            ["C2", "G2", "C3", "E4", "G4"],
            ["G1", "D2", "G2", "B3", "D4"],
        ],
        "densities": [0.75, 1.0, 1.0, 0.85],
        "arp_notes": [2, 3, 4],
        "riser": [0.30, 0.50],
        "impacts": [[0.0, 0.30], [0.25, 0.20], [0.5, 0.58], [0.75, 0.32]],
        "shimmer_from": 0.25,
    },
    "quiet_editorial": {
        "description": "Sparse felt-piano-like plucks and soft pads in C major.",
        "bpm": 96,
        "chords": [
            ["C2", "G2", "E3", "B3", "D4"],
            ["A1", "E2", "C3", "G3", "B3"],
            ["F1", "C2", "A3", "E4", "G4"],
            ["C2", "G2", "E3", "B3", "D4"],
        ],
        "densities": [0.35, 0.6, 0.7, 0.45],
        "arp_notes": [2, 3, 4],
        "riser": [0.36, 0.50],
        "impacts": [[0.0, 0.16], [0.5, 0.30], [0.75, 0.20]],
        "shimmer_from": 0.5,
    },
    "clean_minimal": {
        "description": "Airy, restrained bed with glassy plucks in F major.",
        "bpm": 100,
        "chords": [
            ["F1", "C2", "A3", "E4", "G4"],
            ["D2", "A2", "F3", "C4", "E4"],
            ["Bb1", "F2", "D3", "A3", "C4"],
            ["F1", "C2", "A3", "E4", "G4"],
        ],
        "densities": [0.45, 0.65, 0.65, 0.5],
        "arp_notes": [2, 3, 4],
        "riser": [0.38, 0.52],
        "impacts": [[0.0, 0.12], [0.5, 0.26], [0.75, 0.16]],
        "shimmer_from": 0.5,
    },
}

_NOTE_OFFSETS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def note_to_freq(note: str) -> float:
    """Convert scientific pitch notation ('A4', 'Bb2', 'F#3') to Hz (A4 = 440)."""
    s = note.strip()
    if not s:
        raise RorkError("empty note name")
    letter = s[0].upper()
    if letter not in _NOTE_OFFSETS:
        raise RorkError(f"bad note '{note}'")
    i = 1
    acc = 0
    while i < len(s) and s[i] in "#b":
        acc += 1 if s[i] == "#" else -1
        i += 1
    octave = int(s[i:])
    midi = 12 * (octave + 1) + _NOTE_OFFSETS[letter] + acc
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _window(t: np.ndarray, start: float, end: float, xfade: float) -> np.ndarray:
    """Cosine-crossfaded section window over global time array t."""
    env = np.zeros_like(t)
    a = (t >= start - xfade * 0.5) & (t <= end + xfade * 0.5)
    x = np.clip((t - (start - xfade * 0.5)) / max(xfade, 1e-6), 0.0, 1.0)
    y = np.clip(((end + xfade * 0.5) - t) / max(xfade, 1e-6), 0.0, 1.0)
    env[a] = (0.5 - 0.5 * np.cos(np.pi * np.clip(x[a], 0, 1))) * (0.5 - 0.5 * np.cos(np.pi * np.clip(y[a], 0, 1)))
    return env


def _smoothstep(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def _fft_noise(n: int, sr: int, rng: np.random.Generator, lo: float | None = None, hi: float | None = None, order: int = 2) -> np.ndarray:
    white = rng.standard_normal(n)
    spec = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    gain = np.ones_like(f)
    if hi is not None:
        gain *= 1.0 / np.sqrt(1.0 + (f / hi) ** (2 * order))
    if lo is not None:
        gain *= 1.0 / np.sqrt(1.0 + (lo / np.maximum(f, 1e-6)) ** (2 * order))
    gain[0] = 0.0
    out = np.fft.irfft(spec * gain, n)
    return out / (np.std(out) + 1e-9)


def _add(buf: np.ndarray, sig: np.ndarray, start: int, gain: float = 1.0) -> None:
    """Add mono or stereo sig into stereo buf at sample index start (clipped)."""
    n = buf.shape[1]
    if start >= n:
        return
    s0 = max(0, start)
    off = s0 - start
    length = min(sig.shape[1] - off, n - s0)
    if length <= 0:
        return
    if sig.shape[0] == 1:
        buf[:, s0 : s0 + length] += gain * sig[0, off : off + length]
    else:
        buf[:, s0 : s0 + length] += gain * sig[:, off : off + length]


def _pad_layer(freq: float, t: np.ndarray, env: np.ndarray, rng: np.random.Generator, sr: int) -> np.ndarray:
    """Stereo warm pad note (detuned additive partials with slow movement)."""
    out = np.zeros((2, t.size), dtype=np.float64)
    for ch, detune in ((0, 0.9978), (1, 1.0024)):
        f0 = freq * detune
        sig = np.zeros_like(t)
        # fewer, softer upper partials for high notes
        n_partials = 6 if freq < 220 else (4 if freq < 520 else 2)
        for k in range(1, n_partials + 1):
            amp = 1.0 / (k ** 1.85)
            if k > 1:
                amp *= 0.55 + 0.45 * math.exp(-freq / 500.0)
            lfo_rate = 0.08 + 0.045 * k + 0.01 * rng.random()
            lfo = 0.72 + 0.28 * np.sin(2.0 * math.pi * lfo_rate * t + rng.uniform(0, 2 * math.pi))
            vib = 1.0 + 0.0012 * np.sin(2.0 * math.pi * (4.3 + 0.17 * k) * t + rng.uniform(0, 6.28))
            phase = 2.0 * math.pi * f0 * k * np.cumsum(vib) / sr + rng.uniform(0, 2 * math.pi)
            sig += amp * lfo * np.sin(phase)
        out[ch] = sig * env
    return out * 0.11


def _sub_layer(freq: float, t: np.ndarray, env: np.ndarray) -> np.ndarray:
    f = freq / 2.0 if freq > 60 else freq
    f = max(f, 30.0)
    sig = np.sin(2.0 * math.pi * f * t) + 0.16 * np.sin(2.0 * math.pi * 2.0 * f * t + 0.4)
    # gentle saturation for harmonics on small speakers
    sig = np.tanh(sig * 1.4) / 1.4
    return sig * env * 0.17


def _pluck(freq: float, sr: int, decay: float = 0.17, length_s: float = 0.9) -> np.ndarray:
    n = int(length_s * sr)
    tt = np.arange(n) / sr
    sig = (
        np.sin(2.0 * math.pi * freq * tt)
        + 0.32 * np.sin(2.0 * math.pi * 2.0 * freq * tt + 0.2) * np.exp(-tt / (decay * 0.6))
        + 0.12 * np.sin(2.0 * math.pi * 3.0 * freq * tt + 0.7) * np.exp(-tt / (decay * 0.35))
    )
    attack = 1.0 - np.exp(-tt / 0.004)
    env = attack * np.exp(-tt / decay)
    return sig * env


def _impact(duration: float, sr: int, rng: np.random.Generator, amp: float = 0.45, f_start: float = 82.0, f_end: float = 38.0) -> np.ndarray:
    n = int(duration * sr)
    tt = np.arange(n) / sr
    # pitch sweep with exponential glide
    freq_t = f_end + (f_start - f_end) * np.exp(-tt / 0.16)
    phase = 2.0 * math.pi * np.cumsum(freq_t) / sr
    sub = np.sin(phase) * np.exp(-tt / 0.42) * (1.0 - np.exp(-tt / 0.006))
    sub = np.tanh(sub * 1.5) / 1.5
    thump = _fft_noise(n, sr, rng, lo=40, hi=260, order=2) * np.exp(-tt / 0.10) * 0.42
    click = _fft_noise(n, sr, rng, lo=900, hi=5200, order=2) * np.exp(-tt / 0.025) * 0.12
    air = _fft_noise(n, sr, rng, lo=2600, hi=11000, order=2) * np.exp(-tt / 0.65) * (1.0 - np.exp(-tt / 0.03)) * 0.045
    left = (sub + thump + click + air)
    right = (sub + thump * 0.92 + click * 0.86 + np.roll(air, 173) * 0.95)
    return np.stack([left, right]) * amp


def _riser(duration: float, sr: int, rng: np.random.Generator, f0: float = 196.0, f1: float = 587.33) -> np.ndarray:
    n = int(duration * sr)
    tt = np.arange(n) / sr
    x = tt / duration
    amp = x ** 2.3
    low = _fft_noise(n, sr, rng, lo=180, hi=900, order=1)
    mid = _fft_noise(n, sr, rng, lo=700, hi=3200, order=1)
    high = _fft_noise(n, sr, rng, lo=2500, hi=9000, order=1)
    w1 = _smoothstep(x / 0.45)
    w2 = _smoothstep((x - 0.25) / 0.45)
    noise = low * (1 - w1) + mid * w1 * (1 - 0.5 * w2) + high * w2 * 0.6
    # rising sine swell (two octave glide)
    freq = f0 * (f1 / f0) ** (x ** 1.4)
    phase = 2.0 * math.pi * np.cumsum(freq) / sr
    tone = np.sin(phase) * 0.26 + np.sin(2.0 * phase + 0.3) * 0.08
    trem = 0.75 + 0.25 * np.sin(2.0 * math.pi * (4.0 + 9.0 * x) * tt)
    sig = (noise * 0.30 + tone * trem) * amp
    # tiny 30 ms fade at the very end to avoid a click
    fade_n = int(0.03 * sr)
    sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    sig[-fade_n:] *= np.linspace(1.0, 0.0, fade_n)
    # stereo decorrelation via short delay on right channel
    delay = int(0.012 * sr)
    right = np.concatenate([np.zeros(delay), sig[:-delay]]) * 0.92
    return np.stack([sig, right]) * 0.42


def _whoosh(duration: float, sr: int, rng: np.random.Generator, amp: float = 0.05) -> np.ndarray:
    n = int(duration * sr)
    center = duration / 2.0
    tt = np.arange(n) / sr
    env = np.exp(-((tt - center) ** 2) / (2.0 * (duration * 0.22) ** 2))
    sig = _fft_noise(n, sr, rng, lo=500, hi=3800, order=1) * env
    delay = int(0.009 * sr)
    right = np.concatenate([np.zeros(delay), sig[:-delay]])
    return np.stack([sig, right]) * amp


def _bell(freq: float, sr: int, decay: float = 0.32, length_s: float = 1.4) -> np.ndarray:
    n = int(length_s * sr)
    tt = np.arange(n) / sr
    partials = ((1.0, 1.0, decay), (2.01, 0.28, decay * 0.55), (3.02, 0.14, decay * 0.35), (4.07, 0.06, decay * 0.22))
    sig = np.zeros(n)
    for mult, a, d in partials:
        f = freq * mult
        if f < 16000:
            sig += a * np.sin(2.0 * math.pi * f * tt + 0.1 * mult) * np.exp(-tt / d)
    env = 1.0 - np.exp(-tt / 0.006)
    return sig * env


def synthesize_score(spec: dict[str, Any], out_wav: str | Path) -> dict[str, Any]:
    """Synthesize a stereo WAV score described by *spec* and return metadata."""
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    preset_name = spec.get("preset", "aurora_pulse")
    if preset_name not in SCORE_PRESETS:
        raise RorkError(f"unknown audio preset '{preset_name}' (known: {', '.join(SCORE_PRESETS)})")
    preset = SCORE_PRESETS[preset_name]
    sr = int(spec.get("sample_rate", 48000))
    duration = float(spec.get("duration", 10.0))
    bpm = float(spec.get("bpm", preset.get("bpm", 120)))
    seed = int(spec.get("seed", 20261229))
    peak_target = float(spec.get("peak", 0.89))
    rng = np.random.default_rng(seed)

    n = int(round(duration * sr))
    t = np.arange(n, dtype=np.float64) / sr
    buf = np.zeros((2, n), dtype=np.float64)

    # ---- sections -------------------------------------------------------
    sections_spec = spec.get("sections")
    if sections_spec:
        sections = []
        for s in sections_spec:
            chords = s.get("chord") or s.get("chords")
            if not isinstance(chords, list) or not chords:
                raise RorkError("audio section needs a 'chord' list")
            sections.append(
                {
                    "start": float(s.get("start", s.get("t", 0.0))),
                    "end": float(s.get("end", min(duration, float(s.get("start", s.get("t", 0.0))) + duration / 4))),
                    "chord": list(chords),
                    "density": float(s.get("density", 0.75)),
                }
            )
    else:
        chords = preset["chords"]
        densities = preset.get("densities") or [0.75] * len(chords)
        step = duration / len(chords)
        sections = [
            {"start": i * step, "end": (i + 1) * step if i < len(chords) - 1 else duration, "chord": list(chords[i]), "density": float(densities[i % len(densities)])}
            for i in range(len(chords))
        ]

    events: list[dict[str, Any]] = []
    # ---- pads + sub + shimmer ------------------------------------------
    pad_bus = np.zeros((2, n))
    sub_bus = np.zeros(n)
    xfade = 0.55
    for si, sec in enumerate(sections):
        env = _window(t, sec["start"], sec["end"], xfade)
        freqs = [note_to_freq(x) for x in sec["chord"]]
        # pads: all notes, lightly weighted
        for f in freqs:
            weight = 1.0 if f >= 80 else 1.15
            pad_bus += _pad_layer(f, t, env, rng, sr) * weight
        # sub follows the lowest note
        sub_bus += _sub_layer(freqs[0], t, env)
        events.append({"type": "chord", "start": round(sec["start"], 3), "end": round(sec["end"], 3), "notes": sec["chord"]})

        # high shimmer for sections starting at/after shimmer_from * duration
        if sec["end"] > duration * float(preset.get("shimmer_from", 0.5)):
            for k, f in enumerate(freqs[2:5]):
                fs = f * 4.0
                if fs > 9000:
                    continue
                trem = 0.55 + 0.45 * np.sin(2.0 * math.pi * (0.23 + 0.07 * k) * t + [0.0, 1.7, 3.1][k % 3])
                left = np.sin(2.0 * math.pi * fs * t + 0.2 * k) * env * trem
                right = np.sin(2.0 * math.pi * fs * 1.002 * t + 0.5 * k) * env * trem
                pad_bus[0] += left * 0.011
                pad_bus[1] += right * 0.011

    # a gentle high-pass on the pad bus to keep low end clean for the sub
    pad_spec = np.fft.rfft(pad_bus, axis=1)
    f_pad = np.fft.rfftfreq(n, 1.0 / sr)
    hp = 1.0 / np.sqrt(1.0 + (90.0 / np.maximum(f_pad, 1e-6)) ** 4)
    pad_bus = np.fft.irfft(pad_spec * hp, n, axis=1)
    buf += pad_bus
    buf += sub_bus

    # ---- arpeggio / plucks ---------------------------------------------
    step = 60.0 / bpm / 2.0  # eighth note
    arp_dry = np.zeros((2, n))
    arp_notes_idx = preset.get("arp_notes", [2, 3, 4])
    pattern = [0, 2, 1, 3, 2, 4, 3, 1, 0, 3, 2, 4, 1, 2, 3, 0, 2, 1, 4, 3]
    step_i = 0
    t_cur = step * 1.5  # enters after the first beat-and-a-half
    while t_cur < duration - 0.35:
        sec = next((s for s in sections if s["start"] <= t_cur < s["end"]), sections[-1])
        density = float(sec.get("density", 0.75))
        freqs = [note_to_freq(x) for x in sec["chord"]]
        use = [freqs[min(idx, len(freqs) - 1)] * 2.0 for idx in arp_notes_idx]
        # deterministic "probability": keep notes if threshold passes
        threshold = (math.sin(step_i * 12.9898 + si * 78.233) + 1.0) / 2.0
        if threshold <= density:
            freq = use[pattern[step_i % len(pattern)] % len(use)]
            decay = 0.15 if density < 0.7 else 0.19
            note = _pluck(freq, sr, decay=decay)
            start = int(round(t_cur * sr))
            pan = 0.36 if step_i % 2 == 0 else 0.64
            stereo = np.stack([note * math.sqrt(1.0 - pan), note * math.sqrt(pan)])
            _add(arp_dry, stereo, start, 0.22)
        step_i += 1
        t_cur += step
    # ping-pong delay echoes (dotted-eighth feel)
    delay_s = step * 1.5
    arp_wet = arp_dry.copy()
    for k in range(1, 6):
        g = 0.30 * (0.66 ** (k - 1))
        d = int(round(delay_s * k * sr))
        shifted = np.zeros_like(arp_dry)
        if d < n:
            shifted[:, d:] = arp_dry[:, : n - d] * g
            if k % 2 == 1:
                shifted = shifted[::-1]
            arp_wet += shifted
    buf += arp_wet

    # ---- riser into the midpoint ---------------------------------------
    riser_frac = preset.get("riser", [0.32, 0.5])
    r0, r1 = float(riser_frac[0]) * duration, float(riser_frac[1]) * duration
    if r1 > r0 + 0.2:
        root_mid = sections[min(len(sections) - 1, int(len(sections) / 2))]["chord"]
        f0 = note_to_freq(root_mid[0]) * 2.0
        if f0 < 120:
            f0 *= 2.0
        ris = _riser(r1 - r0, sr, rng, f0=min(f0, 320.0), f1=min(f0 * 2.5, 880.0))
        _add(buf, ris, int(round(r0 * sr)), 0.38)
        events.append({"type": "riser", "start": round(r0, 3), "end": round(r1, 3)})

    # ---- impacts / booms -------------------------------------------------
    for frac, amp in preset.get("impacts", [[0.5, 0.5]]):
        at = float(frac) * duration
        imp = _impact(2.2, sr, rng, amp=1.0, f_start=88.0 if frac == 0.0 else 78.0, f_end=36.0)
        _add(buf, imp, int(round(at * sr)), float(amp) * 0.62)
        events.append({"type": "impact", "t": round(at, 3), "amp": float(amp)})
    # airy crash on the two biggest impacts (≥ 0.3)
    for frac, amp in preset.get("impacts", []):
        if amp >= 0.3:
            n_c = int(1.6 * sr)
            tt = np.arange(n_c) / sr
            env = (1.0 - np.exp(-tt / 0.025)) * np.exp(-tt / 0.55)
            air_l = _fft_noise(n_c, sr, rng, lo=3200, hi=11000, order=2) * env
            air_r = _fft_noise(n_c, sr, rng, lo=3200, hi=11000, order=2) * env
            _add(buf, np.stack([air_l, air_r]), int(round(float(frac) * duration * sr)), 0.055)

    # ---- whooshes on cuts ------------------------------------------------
    cut = 0.0
    for sec in sections[:-1]:
        cut = sec["end"]
        if abs(cut - r1) < 0.05:
            continue  # riser already fills this cut
        wh = _whoosh(0.55, sr, rng, amp=0.055)
        _add(buf, wh, int(round((cut - 0.275) * sr)), 1.0)
        events.append({"type": "whoosh", "t": round(cut, 3)})

    # ---- bells on the final section -------------------------------------
    final_sec = sections[-1]
    final_freqs = [note_to_freq(x) for x in final_sec["chord"]]
    for i, idx in enumerate((2, 4, 3)):
        at = final_sec["start"] + 0.25 + i * step * 2.0
        if at < duration - 0.4:
            bell = _bell(final_freqs[min(idx, len(final_freqs) - 1)] * 2.0, sr, decay=0.30)
            pan = [0.42, 0.58, 0.5][i % 3]
            _add(buf, np.stack([bell * math.sqrt(1 - pan), bell * math.sqrt(pan)]), int(round(at * sr)), 0.12)
            events.append({"type": "bell", "t": round(at, 3), "freq": round(final_freqs[min(idx, len(final_freqs) - 1)] * 2.0, 2)})

    # ---- master chain -----------------------------------------------------
    # DC / rumble high-pass at 26 Hz
    sp = np.fft.rfft(buf, axis=1)
    f = np.fft.rfftfreq(n, 1.0 / sr)
    hp = 1.0 / np.sqrt(1.0 + (26.0 / np.maximum(f, 1e-6)) ** 4)
    buf = np.fft.irfft(sp * hp, n, axis=1)
    # global fades (avoid clicks at head/tail)
    fade_in = min(0.30, duration * 0.1)
    fade_out = min(0.55, duration * 0.15)
    n_in, n_out = int(fade_in * sr), int(fade_out * sr)
    fin = np.ones(n)
    fin[:n_in] = np.sin(np.linspace(0, math.pi / 2, n_in)) ** 2
    fout = np.ones(n)
    fout[-n_out:] = np.cos(np.linspace(0, math.pi / 2, n_out)) ** 2
    buf *= (fin * fout)[None, :]
    # soft saturation + peak normalise
    peak_raw = float(np.max(np.abs(buf))) or 1.0
    buf = np.tanh(buf * (1.15 / max(peak_raw, 0.5))) * (peak_raw / 1.15) if peak_raw > 0.5 else buf
    peak = float(np.max(np.abs(buf))) or 1.0
    buf *= peak_target / peak

    # 16-bit PCM with TPDF dither
    dither = (rng.random(buf.shape) - rng.random(buf.shape)) / 32768.0
    pcm = np.clip(np.round((buf + dither) * 32767.0), -32768, 32767).astype("<i2")
    interleaved = np.empty(n * 2, dtype="<i2")
    interleaved[0::2] = pcm[0]
    interleaved[1::2] = pcm[1]
    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(interleaved.tobytes())

    rms = float(np.sqrt(np.mean(buf ** 2)))
    meta = {
        "preset": preset_name,
        "description": preset.get("description", ""),
        "sample_rate": sr,
        "duration": duration,
        "channels": 2,
        "bpm": bpm,
        "sections": [{"start": s["start"], "end": s["end"], "chord": s["chord"], "density": s["density"]} for s in sections],
        "events": sorted(events, key=lambda e: e.get("start", e.get("t", 0.0))),
        "peak_dbfs": round(20 * math.log10(float(np.max(np.abs(buf))) + 1e-9), 2),
        "rms_dbfs": round(20 * math.log10(rms + 1e-9), 2),
        "engine": "numpy-synth",
        "seed": seed,
    }
    return meta


def synthesize_to(spec: dict[str, Any], wav_path: str | Path, meta_path: str | Path | None = None) -> dict[str, Any]:
    meta = synthesize_score(spec, wav_path)
    meta["file"] = str(wav_path)
    if meta_path:
        write_json(meta_path, meta)
    return meta
