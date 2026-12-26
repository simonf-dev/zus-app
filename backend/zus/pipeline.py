"""Celá analýza: noty + nahrávka -> JSON výsledek po notách a taktech."""

from __future__ import annotations

import os
import time
import zipfile

import numpy as np

from . import audio as audio_mod
from .align import align
from .evaluate import evaluate
from .onsets import onset_envelope
from .pitch import HOP_S, PitchTrack, track
from .score import load_score


def analyze(musicxml_path: str, audio_path: str, tempo_bpm: float | None = None, thresholds: dict | None = None, backend: str = "auto", model: str = "tiny", track_cache: str | None = None) -> dict:
    """`track_cache`: soubor se změřeným průběhem tónu; nové hodnocení téže nahrávky ho nemusí měřit znovu."""
    t0 = time.perf_counter()
    timings = {}
    score = load_score(musicxml_path, tempo_bpm)
    if not score.notes:
        raise ValueError("V notách nejsou žádné noty.")
    timings["score"] = time.perf_counter() - t0

    t = time.perf_counter()
    au = audio_mod.prepare(audio_path)
    timings["audio"] = time.perf_counter() - t
    if len(au.y) < au.sr * 0.5:
        raise ValueError("Nahrávka je prázdná nebo příliš krátká.")

    t = time.perf_counter()
    tr = _cached_track(au, backend, model, track_cache)
    timings["pitch"] = time.perf_counter() - t

    voiced_s = float(np.sum(tr.conf >= 0.5)) * HOP_S
    if voiced_s < max(1.5, 0.15 * score.duration_s):
        raise ValueError("V nahrávce skoro není slyšet hra. Zkontroluj mikrofon a hraj blíž k telefonu.")

    t = time.perf_counter()
    hop = int(round(HOP_S * au.sr))
    env = onset_envelope(au.y, au.sr, hop, len(tr.times), tr.rms_db)
    timings["onsets"] = time.perf_counter() - t

    t = time.perf_counter()
    targets = np.array([n.midi for n in score.notes])
    durs = np.array([n.dur_s for n in score.notes])
    # 1. průchod s tempem z not; když žák hraje výrazně rychleji, model délky not
    # by byl moc přísný -> 2. průchod s odhadnutým tempem (pomalejší hra nevadí)
    al = align(tr.midi, tr.conf, targets, env, durs, HOP_S, tempo_scale=1.0)
    scale = _tempo_scale(al, score)
    if scale < 0.85:
        al = align(tr.midi, tr.conf, targets, env, durs, HOP_S, tempo_scale=scale)
    # další průchod se skutečnou výškou žákových tónů: kdo hraje C soustavně o čtvrttón níž,
    # má ho přesně mezi C a H a první průchod je zamění
    bias = _pitch_bias(tr, al, targets)
    if np.any(np.abs(bias) > 0.12):
        al = align(tr.midi, tr.conf, targets + bias, env, durs, HOP_S, tempo_scale=min(scale, 1.0) if scale < 0.85 else 1.0, dead_zone=0.4)
    timings["align"] = time.perf_counter() - t

    t = time.perf_counter()
    result = evaluate(score, tr, al, env, thresholds=thresholds, audio_offset_s=au.offset_s, y=au.y, sr=au.sr)
    timings["evaluate"] = time.perf_counter() - t

    timings["total"] = time.perf_counter() - t0
    result["audio"] = {"duration_s": round(au.original_duration_s, 2), "trim_offset_s": round(au.offset_s, 3)}
    result["timings_s"] = {k: round(v, 3) for k, v in timings.items()}
    result["score_title"] = score.title
    return result


TRACK_VERSION = 1  # zvýšit, když se změní měření výšky nebo ořez zvuku


def _cached_track(au, backend: str, model: str, path: str | None) -> PitchTrack:
    key = f"{TRACK_VERSION}/{backend}/{model}/{len(au.y)}"
    if path and os.path.exists(path):
        try:
            with np.load(path) as z:
                if str(z["key"]) == key:
                    return PitchTrack(times=z["times"], midi=z["midi"], conf=z["conf"], rms_db=z["rms_db"], backend=str(z["backend"]))
        except (OSError, ValueError, KeyError, zipfile.BadZipFile):
            pass  # poškozený soubor: změřit znovu
    tr = track(au.y, au.sr, backend=backend, model=model)
    if path:
        with open(path, "wb") as f:
            np.savez_compressed(f, key=key, times=tr.times, midi=tr.midi, conf=tr.conf, rms_db=tr.rms_db, backend=tr.backend)
    return tr


def _pitch_bias(tr, al, targets) -> np.ndarray:
    """O kolik půltónů žák hraje každou notu jinak: medián pro danou výšku (aspoň 3 noty), jinak celkový."""
    dev = np.full(len(targets), np.nan)
    for i, ((s, e), sk) in enumerate(zip(al.note_frames, al.skipped)):
        v = (tr.conf[s:e] >= 0.5) & ~np.isnan(tr.midi[s:e])
        if not sk and v.sum() >= 8:
            d = float(np.median(tr.midi[s:e][v])) - targets[i]
            if abs(d) < 0.8:
                dev[i] = d
    ok = ~np.isnan(dev)
    if ok.sum() < 5:
        return np.zeros(len(targets))
    out = np.full(len(targets), float(np.median(dev[ok])))
    for p in np.unique(targets):
        m = ok & (targets == p)
        if m.sum() >= 3:
            out[targets == p] = float(np.median(dev[m]))
    return np.clip(out, -0.6, 0.6)


def _tempo_scale(al, score) -> float:
    """Poměr hraného a notového trvání (Theil-Sen přes nástupy zahraných not)."""
    from scipy.stats import theilslopes

    xs, ys = [], []
    for n, (s, e), sk in zip(score.notes, al.note_frames, al.skipped):
        if not sk and e > s:
            xs.append(n.start_s)
            ys.append(s * HOP_S)
    if len(xs) < 4:
        return 1.0
    slope = theilslopes(ys, xs)[0]
    return float(np.clip(slope, 0.4, 2.5))
