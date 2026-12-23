"""Přesná výška noty z harmonického hřebene.

CREPE tiny je rychlý, ale v šumu u některých not ujede o 10–20 centů. Výška celé
noty se proto dopočítá ze spektra stabilní části: hledá se f0 (v okolí odhadu
z CREPE), pro kterou je součet amplitud harmonických k·f0 největší. Vibrato se tím
zprůměruje na střed, jako ho vnímá ucho.
"""

from __future__ import annotations

import numpy as np

NFFT = 1 << 16
MAX_HARM = 10
FMAX_H = 7000.0


def refine_midi(y: np.ndarray, sr: int, start_s: float, end_s: float, approx_midi: float, search_cents: float = 45.0) -> float | None:
    a, b = int(start_s * sr), int(end_s * sr)
    if b - a < int(0.06 * sr):
        return None
    seg = y[a:b].astype(np.float64)
    seg = seg - seg.mean()
    if np.max(np.abs(seg)) < 1e-5:
        return None
    w = np.hanning(len(seg))
    n = max(NFFT, 1 << int(np.ceil(np.log2(len(seg) * 4))))
    spec = np.abs(np.fft.rfft(seg * w, n))
    spec = np.sqrt(spec)  # stlačení, ať jedna harmonická nepřebije ostatní
    df = sr / n
    cents = np.arange(-search_cents, search_cents + 0.25, 0.5)
    f0s = 440.0 * 2 ** ((approx_midi - 69 + cents / 100.0) / 12.0)
    ks = np.arange(1, MAX_HARM + 1)
    freqs = f0s[:, None] * ks[None, :]
    valid = freqs < min(FMAX_H, sr / 2 - 50)
    idx = freqs / df
    lo = np.floor(idx).astype(int)
    frac = idx - lo
    lo = np.clip(lo, 0, len(spec) - 2)
    val = spec[lo] * (1 - frac) + spec[lo + 1] * frac
    score = np.where(valid, val, 0.0).sum(axis=1)
    k = int(np.argmax(score))
    if k == 0 or k == len(cents) - 1:
        return None  # maximum na kraji okna = odhad z CREPE je mimo, nevěřit
    # parabolická interpolace
    s0, s1, s2 = score[k - 1], score[k], score[k + 1]
    den = s0 - 2 * s1 + s2
    off = 0.5 * (s0 - s2) / den if den != 0 else 0.0
    c = cents[k] + off * 0.5
    return float(approx_midi + c / 100.0)
