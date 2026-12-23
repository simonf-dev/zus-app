"""Syntetické „houslové“ nahrávky se známými chybami pro eval.py.

Nejde o věrnou syntézu houslí – cílem je mít nahrávky, které mají vlastnosti, na
kterých analýza může selhat: měkké nasazení, vibrato, šum smyčce, kolísání tempa,
opakované tóny, šum v místnosti, dozvuk, televize v pozadí, oříznuté pásmo mobilu.

Skutečné dětské nahrávky to nenahradí (viz spec kap. 7).
"""

from __future__ import annotations

import csv
import json
import os
import sys
from dataclasses import dataclass, field

import numpy as np
import soundfile as sf
from scipy.signal import butter, fftconvolve, lfilter, sosfilt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from zus.score import load_score  # noqa: E402

SR = 44100


@dataclass
class Perf:
    """Jak „žák“ hraje."""

    tempo_factor: float = 1.0  # 0.85 = o 15 % pomaleji
    onset_jitter_s: float = 0.012
    cents_sigma: float = 5.0
    vibrato_cents: float = 12.0
    vibrato_rate: float = 5.5
    gap_s: float = 0.025  # mezera při změně smyčce
    cents_err: dict[int, float] = field(default_factory=dict)  # idx -> centy
    shift_beats: dict[int, float] = field(default_factory=dict)  # idx -> posun nástupu v dobách (+ = pozdě)
    missing: set[int] = field(default_factory=set)
    extra_after: dict[int, float] = field(default_factory=dict)  # idx -> MIDI navíc zahraného tónu
    accel: tuple[int, int, float] | None = None  # (od taktu idx, do taktu idx, konečný faktor tempa)
    cheap: bool = False
    seed: int = 0


@dataclass
class Env:
    noise_snr_db: float | None = None
    reverb_rt60: float | None = None
    phone: bool = False
    tv_db: float | None = None  # hlasitost TV vůči houslím
    gain: float = 0.5


def render(score, perf: Perf, env: Env) -> np.ndarray:
    rng = np.random.default_rng(perf.seed)
    sec_q = 60.0 / score.tempo_qpm
    # časová osa s případným zrychlením
    m_start = {m["measure_idx"]: m["start_q"] for m in score.measures}

    def warp(q: float) -> float:
        """čtvrťová doba -> sekundy hrané."""
        if perf.accel is None:
            return q * sec_q / perf.tempo_factor
        a, b, f = perf.accel
        qa, qb = m_start[a], m_start.get(b + 1, score.measures[-1]["start_q"] + score.measures[-1]["dur_q"])
        base = sec_q / perf.tempo_factor
        if q <= qa:
            return q * base
        # lineární růst tempa z 1 na f během [qa, qb], pak drží f
        def integ(x):
            span = qb - qa
            u = min(x, qb) - qa
            k = (f - 1.0) / span
            # integrál 1/(1 + k u) du
            t = np.log1p(k * u) / k if abs(k) > 1e-9 else u
            if x > qb:
                t += (x - qb) / f
            return t

        return qa * base + integ(q) * base

    events = []  # (t0, t1, midi_target, cents)
    beat_s = score.beat_q * sec_q / perf.tempo_factor
    t_shift = 0.0
    for n in score.notes:
        t0 = warp(n.start_q) + t_shift
        t1 = warp(n.start_q + n.dur_q) + t_shift
        if n.idx in perf.missing:
            # dítě notu přeskočí a jede dál -> další noty dříve
            t_shift -= t1 - t0
            continue
        t0 += rng.normal(0, perf.onset_jitter_s)
        if n.idx in perf.shift_beats:
            t0 += perf.shift_beats[n.idx] * beat_s
        cents = rng.normal(0, perf.cents_sigma) + perf.cents_err.get(n.idx, 0.0)
        events.append([t0, t1, n.midi, cents])
        if n.idx in perf.extra_after:
            d = min(0.25, 0.5 * (t1 - t0))
            # navíc zahraný tón: zabere čas, další noty se posunou
            events.append([t1, t1 + d, perf.extra_after[n.idx], rng.normal(0, perf.cents_sigma)])
            t_shift += d
    # konce = začátek další noty (legato / détaché mezera)
    events.sort(key=lambda e: e[0])
    for k in range(len(events) - 1):
        events[k][1] = min(events[k][1], events[k + 1][0])
    lead = 0.8 + rng.uniform(0, 0.4)
    total = events[-1][1] + lead + 1.0
    y = np.zeros(int(total * SR) + SR)

    for (t0, t1, midi, cents) in events:
        dur = max(0.05, t1 - t0 - perf.gap_s)
        y_note = _violin_note(midi, cents, dur, perf, rng)
        i0 = int((t0 + lead) * SR)
        y[i0 : i0 + len(y_note)] += y_note[: max(0, len(y) - i0)]

    y = _body(y)
    return _apply_env(y, env, rng)


def _violin_note(midi, cents, dur, perf: Perf, rng) -> np.ndarray:
    n = int(dur * SR)
    t = np.arange(n) / SR
    f0 = 440.0 * 2 ** ((midi - 69 + cents / 100.0) / 12.0)
    # vibrato až po nasazení, náhodně slabší/silnější
    vib_depth = perf.vibrato_cents * rng.uniform(0.5, 1.2) * np.clip((t - 0.15) / 0.2, 0, 1)
    vib = vib_depth * np.sin(2 * np.pi * perf.vibrato_rate * rng.uniform(0.9, 1.1) * t + rng.uniform(0, 6.28))
    drift = np.cumsum(rng.normal(0, 0.3, n)) / np.sqrt(SR) * 20  # pomalé kolísání v centech
    # scoop při nasazení (dítě „najíždí“ na tón)
    scoop = -rng.uniform(0, 25) * np.exp(-t / 0.04)
    if perf.cheap:
        drift *= 2.5
    f = f0 * 2 ** ((vib + drift + scoop) / 1200.0)
    phase = 2 * np.pi * np.cumsum(f) / SR
    out = np.zeros(n)
    kmax = int(min(30, 7000 / f0))
    for k in range(1, kmax + 1):
        amp = 1.0 / k**0.9
        if perf.cheap and k == 1:
            amp *= 0.4
        out += amp * np.sin(k * phase + rng.uniform(0, 6.28))
    # obálka: měkké nasazení smyčcem
    att = rng.uniform(0.03, 0.08)
    rel = 0.03
    envl = np.minimum(1.0, t / att) * np.minimum(1.0, (dur - t) / rel)
    envl *= 1.0 + 0.08 * np.sin(2 * np.pi * rng.uniform(0.5, 2) * t)  # tlak smyčce
    envl *= rng.uniform(0.7, 1.0)
    noise = rng.normal(0, 1, n)
    b, a = butter(2, [min(0.99, 2 * f0 / SR), min(0.995, 8 * f0 / SR)], btype="band")
    bow = lfilter(b, a, noise) * (0.15 if perf.cheap else 0.05)
    # chraplavé nasazení
    scratch = rng.normal(0, 1, n) * np.exp(-t / 0.03) * (0.4 if perf.cheap else 0.15)
    return (out * 0.2 + bow + scratch * 0.2) * envl


def _body(y):
    # pár rezonancí ozvučné skříně
    for fc, q, g in [(280, 4, 0.6), (450, 3, 0.4), (2800, 2, 0.3)]:
        w = fc / (SR / 2)
        b, a = butter(2, [w / (1 + 1 / q), min(0.99, w * (1 + 1 / q))], btype="band")
        y = y + g * lfilter(b, a, y)
    return y


def _pink(n, rng):
    w = rng.normal(0, 1, n)
    b = [0.049922035, -0.095993537, 0.050612699, -0.004408786]
    a = [1, -2.494956002, 2.017265875, -0.522189400]
    return lfilter(b, a, w)


def _tv(n, rng):
    """Řeč z televize: hlasivkové pulzy 100–250 Hz přes formanty, slabiková modulace."""
    t = np.arange(n) / SR
    f0 = 150 + 50 * np.sin(2 * np.pi * 0.3 * t) + 30 * np.sin(2 * np.pi * 1.7 * t)
    phase = np.cumsum(f0) / SR
    pulses = (np.diff(np.floor(phase), prepend=0) > 0).astype(float)
    x = pulses + 0.1 * rng.normal(0, 1, n)
    y = np.zeros(n)
    for fc in (500, 1500, 2500):
        b, a = butter(2, [fc * 0.85 / (SR / 2), fc * 1.15 / (SR / 2)], btype="band")
        y += lfilter(b, a, x)
    syll = np.clip(np.sin(2 * np.pi * 4 * t + 2 * np.sin(2 * np.pi * 0.5 * t)), 0, 1)
    pauses = (np.sin(2 * np.pi * 0.15 * t) > -0.3).astype(float)
    return y * syll * pauses


def _apply_env(y, env: Env, rng):
    y = y / (np.max(np.abs(y)) + 1e-9)
    if env.reverb_rt60:
        L = int(env.reverb_rt60 * SR)
        tt = np.arange(L) / SR
        rir = rng.normal(0, 1, L) * np.exp(-6.9 * tt / env.reverb_rt60)
        rir[0] = 8.0
        y = fftconvolve(y, rir)[: len(y)]
        y /= np.max(np.abs(y)) + 1e-9
    sig_rms = np.sqrt(np.mean(y[np.abs(y) > 0.01] ** 2)) if np.any(np.abs(y) > 0.01) else 0.1
    if env.tv_db is not None:
        tv = _tv(len(y), rng)
        tv *= sig_rms * 10 ** (env.tv_db / 20) / (np.sqrt(np.mean(tv**2)) + 1e-9)
        y = y + tv
    if env.noise_snr_db is not None:
        nz = _pink(len(y), rng)
        nz *= sig_rms * 10 ** (-env.noise_snr_db / 20) / (np.sqrt(np.mean(nz**2)) + 1e-9)
        y = y + nz
    if env.phone:
        sos = butter(4, [300 / (SR / 2), 4000 / (SR / 2)], btype="band", output="sos")
        y = sosfilt(sos, y)
        y = np.tanh(3 * y) / 3  # AGC/komprese mobilu
    y = y / (np.max(np.abs(y)) + 1e-9) * env.gain
    return y.astype(np.float32)


# ---------------------------------------------------------------------------
# Testovací sada (spec kap. 7): 5 čistých, 10 s chybami, 5 v horších podmínkách
# ---------------------------------------------------------------------------


def _q(score, measure_idx, note_index):
    for n in score.notes:
        if n.measure_idx == measure_idx and n.note_index == note_index:
            return n.idx
    raise KeyError((measure_idx, note_index))


def test_set(scores: dict):
    S, E, V = scores["stupnice_d"], scores["etuda_detache"], scores["valcik_amoll"]
    q = _q
    sets = []

    def add(name, sc_key, perf, env=None):
        sets.append((name, sc_key, perf, env or Env()))

    # --- 5 čistých
    add("01_cista_stupnice", "stupnice_d", Perf(seed=1))
    add("02_cista_detache", "etuda_detache", Perf(seed=2))
    add("03_cisty_valcik", "valcik_amoll", Perf(seed=3))
    add("04_cista_detache_pomalu", "etuda_detache", Perf(seed=4, tempo_factor=0.82))
    add("05_cisty_valcik_rychle", "valcik_amoll", Perf(seed=5, tempo_factor=1.1, vibrato_cents=18))

    # --- 10 se záměrnými chybami
    add("06_stupnice_ctvrtton", "stupnice_d", Perf(seed=6, cents_err={q(S, 1, 2): 50, q(S, 1, 3): 45, q(S, 5, 1): -50}))
    add("07_stupnice_vynechana", "stupnice_d", Perf(seed=7, missing={q(S, 2, 1)}, cents_err={q(S, 6, 0): -48}))
    add("08_detache_rytmus", "etuda_detache", Perf(seed=8, shift_beats={q(E, 2, 4): 0.35, q(E, 5, 2): 0.4}))
    add("09_detache_ctvrtton", "etuda_detache", Perf(seed=9, cents_err={q(E, 1, 2): 50, q(E, 1, 3): 50, q(E, 6, 0): -45}))
    add("10_detache_navic", "etuda_detache", Perf(seed=10, extra_after={q(E, 3, 3): 76.0}, missing={q(E, 6, 5)}))
    add("11_detache_zrychleni", "etuda_detache", Perf(seed=11, accel=(4, 6, 1.35)))
    add("12_valcik_ctvrtton", "valcik_amoll", Perf(seed=12, cents_err={q(V, 1, 0): 50, q(V, 8, 0): -55, q(V, 9, 1): 50}))
    add("13_valcik_rytmus_vynechana", "valcik_amoll", Perf(seed=13, shift_beats={q(V, 6, 2): 0.35}, missing={q(V, 9, 1)}))
    add("14_valcik_mix", "valcik_amoll", Perf(seed=14, tempo_factor=0.9, cents_err={q(V, 0, 1): -50}, extra_after={q(V, 4, 1): 71.0}, shift_beats={q(V, 10, 1): 0.4}))
    add("15_stupnice_mix", "stupnice_d", Perf(seed=15, tempo_factor=0.85, cents_err={q(S, 3, 1): 50}, missing={q(S, 4, 2)}, shift_beats={q(S, 6, 2): 0.4}))

    # --- 5 v horších podmínkách
    add("16_sum_mistnost", "etuda_detache", Perf(seed=16, cents_err={q(E, 4, 3): 50}), Env(noise_snr_db=12, reverb_rt60=0.6))
    add("17_levne_housle", "stupnice_d", Perf(seed=17, cheap=True, cents_sigma=8, cents_err={q(S, 2, 3): -50}), Env(noise_snr_db=20))
    add("18_mobil_daleko", "valcik_amoll", Perf(seed=18, cents_err={q(V, 5, 0): 50}), Env(phone=True, reverb_rt60=0.9, noise_snr_db=15, gain=0.2))
    add("19_televize", "etuda_detache", Perf(seed=19, missing={q(E, 2, 6)}), Env(tv_db=-10, noise_snr_db=25))
    add("20_vse_spatne", "valcik_amoll", Perf(seed=20, cheap=True, cents_sigma=8, tempo_factor=0.85, cents_err={q(V, 2, 0): -50}), Env(phone=True, tv_db=-14, reverb_rt60=0.5, noise_snr_db=12))
    return sets


def _annotations(name, score, perf: Perf):
    rows = []
    by_idx = {n.idx: n for n in score.notes}
    for i, c in perf.cents_err.items():
        if abs(c) >= 30:
            rows.append((name, by_idx[i].measure, by_idx[i].note_index, "intonace"))
    for i in perf.shift_beats:
        rows.append((name, by_idx[i].measure, by_idx[i].note_index, "rytmus"))
    for i in perf.missing:
        rows.append((name, by_idx[i].measure, by_idx[i].note_index, "vynechana"))
    for i in perf.extra_after:
        rows.append((name, by_idx[i].measure, by_idx[i].note_index, "navic"))
    if perf.accel:
        # zrychlí v taktech a..b a nové tempo už drží -> tempo se liší od a do konce
        a, b, _ = perf.accel
        for m in score.measures:
            if a <= m["measure_idx"]:
                rows.append((name, m["measure"], "", "tempo"))
    return rows


def main():
    root = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..", "testdata")
    scores_dir = os.path.join(root, "scores")
    rec_dir = os.path.join(root, "recordings")
    os.makedirs(rec_dir, exist_ok=True)
    scores = {k: load_score(os.path.join(scores_dir, f"{k}.musicxml")) for k in ("stupnice_d", "etuda_detache", "valcik_amoll")}
    rows = []
    manifest = []
    for name, key, perf, env in test_set(scores):
        y = render(scores[key], perf, env)
        path = os.path.join(rec_dir, f"{name}.wav")
        sf.write(path, y, SR)
        rows += _annotations(name, scores[key], perf)
        manifest.append({"recording": name, "score": key, "tempo_bpm": scores[key].tempo_qpm / scores[key].beat_q})
        print(f"{name}: {len(y) / SR:.1f} s")
    with open(os.path.join(root, "annotations.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["recording", "measure", "note_index", "type"])
        w.writerows(rows)
    with open(os.path.join(root, "manifest.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["recording", "score", "tempo_bpm"])
        w.writeheader()
        w.writerows(manifest)
    print(json.dumps({"recordings": len(manifest), "annotations": len(rows)}))


if __name__ == "__main__":
    main()
