"""Výška tónu po 10 ms: frekvence + jistota.

Backendy:
  - "crepe" (torchcrepe, model tiny/full) – výchozí, když je torchcrepe k dispozici,
  - "pyin" (librosa) – bez torch, pomalejší a o něco méně odolný proti šumu.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import numpy as np

HOP_S = 0.010
FMIN = 180.0  # pod prázdnou G (196 Hz)
FMAX = 2800.0  # cca F7
CREPE_HOP_S = float(os.environ.get("ZUS_CREPE_HOP_MS", "20")) / 1000.0
SILENCE_DB = -45.0  # tišší rámce (vůči 95. percentilu) se neanalyzují


@dataclass
class PitchTrack:
    times: np.ndarray  # s, vzhledem k ořezanému zvuku
    midi: np.ndarray  # float MIDI, nan kde neznělo
    conf: np.ndarray  # 0..1
    rms_db: np.ndarray  # hlasitost rámce v dB vzhledem k 95. percentilu
    backend: str


def _rms_db(y: np.ndarray, sr: int, hop: int, n_frames: int) -> np.ndarray:
    import librosa

    rms = librosa.feature.rms(y=y, frame_length=hop * 4, hop_length=hop, center=True)[0]
    rms = _fit(rms, n_frames)
    ref = np.percentile(rms, 95) + 1e-9
    return 20 * np.log10(rms / ref + 1e-9)


def _fit(a: np.ndarray, n: int) -> np.ndarray:
    if len(a) >= n:
        return a[:n]
    return np.pad(a, (0, n - len(a)), mode="edge")


def hz_to_midi(f: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return 69.0 + 12.0 * np.log2(f / 440.0)


def track(y: np.ndarray, sr: int, backend: str = "auto", model: str = "tiny") -> PitchTrack:
    hop = int(round(HOP_S * sr))
    n_frames = 1 + len(y) // hop
    if backend == "auto":
        try:
            import torchcrepe  # noqa: F401

            backend = "crepe"
        except ImportError:
            backend = "pyin"

    rms_db = _rms_db(y, sr, hop, n_frames)
    if backend == "crepe":
        midi, conf = _crepe(y, sr, hop, model, active=rms_db >= SILENCE_DB)
    elif backend == "pyin":
        midi, conf = _pyin(y, sr, hop)
    else:
        raise ValueError(f"neznámý backend {backend}")

    midi = _fit(midi, n_frames)
    conf = _fit(conf, n_frames)
    # ticho nemá výšku, ať si model myslí cokoliv
    conf = np.where(rms_db < SILENCE_DB, 0.0, conf)
    times = np.arange(n_frames) * HOP_S
    return PitchTrack(times=times, midi=midi, conf=conf, rms_db=rms_db, backend=f"{backend}" + (f"-{model}" if backend == "crepe" else ""))


def _crepe(y, sr, hop10, model, active: np.ndarray):
    """CREPE jen na rámcích, kde něco zní (ticho se stejně zahazuje) – šetří čas.

    Síť běží po CREPE_HOP_S (výchozí 20 ms) a výsledek se interpoluje na mřížku 10 ms.
    Přesnou výšku noty pak stejně určuje harmonický hřeben (refine.py).
    """
    import torch
    import torchcrepe

    # torchcrepe přičítá k výšce náhodný šum (až ±20 centů, do vah navíc jednou za běh procesu):
    # tatáž nahrávka by pak po restartu mohla dopadnout jinak
    torchcrepe.convert.dither = lambda cents: cents

    step = max(1, int(round(CREPE_HOP_S / HOP_S)))
    hop = hop10 * step
    n10 = 1 + len(y) // hop10
    active = np.asarray(active)[: n10]
    active_c = np.array([active[j * step : (j + 1) * step].any() for j in range(1 + len(y) // hop)])
    torch.set_num_threads(max(1, min(8, torch.get_num_threads())))
    audio = torch.from_numpy(np.ascontiguousarray(y, dtype=np.float32))[None, :]
    with torch.inference_mode():
        frames = next(torchcrepe.preprocess(audio, sr, hop, None, "cpu", True))
        N = frames.shape[0]
        act = np.zeros(N, dtype=bool)
        act[: min(N, len(active_c))] = active_c[:N]
        # rozšířit o 3 rámce, ať se nástupy nezaříznou
        idx = np.where(np.convolve(act, np.ones(7), mode="same") > 0)[0]
        probs = torch.zeros((N, torchcrepe.PITCH_BINS))
        for i in range(0, len(idx), 1024):
            sel = torch.from_numpy(idx[i : i + 1024])
            probs[sel] = torchcrepe.infer(frames[sel], model)
        probs = probs.T[None]  # (1, 360, N)
        # Viterbi v torchcrepe počítá s krokem 10 ms (max ~2,4 půltónu na rámec);
        # při hrubším kroku by přežehlil krátké skoky, proto bez vyhlazení
        decoder = torchcrepe.decode.viterbi if step == 1 else torchcrepe.decode.weighted_argmax
        f0, per = torchcrepe.postprocess(probs, FMIN, FMAX, decoder, return_periodicity=True)
        per = torchcrepe.filter.median(per, 3)
    f0 = f0[0].numpy().astype(np.float64)
    per = per[0].numpy().astype(np.float64)
    per[~np.isin(np.arange(N), idx)] = 0.0
    midi = hz_to_midi(f0)
    if step == 1:
        return midi, np.clip(per, 0.0, 1.0)
    # na mřížku 10 ms: výška lineárně (v MIDI), jistota také
    tc = np.arange(N) * step
    t10 = np.arange(n10)
    midi10 = np.interp(t10, tc, midi)
    per10 = np.interp(t10, tc, per)
    # přes skok výšky (> 1 půltón mezi sousedními rámci) neinterpolovat, vzít bližší
    jump = np.abs(np.diff(midi)) > 1.0
    j = np.clip(t10 // step, 0, N - 2)
    near = np.where((t10 - tc[j]) < step / 2, midi[j], midi[j + 1])
    midi10 = np.where(jump[j], near, midi10)
    return midi10, np.clip(per10, 0.0, 1.0)


def _pyin(y, sr, hop):
    import librosa

    f0, _vf, vprob = librosa.pyin(
        y, fmin=FMIN, fmax=FMAX, sr=sr, frame_length=1024, hop_length=hop, center=True, resolution=0.1, max_transition_rate=60
    )
    midi = hz_to_midi(np.where(np.isnan(f0), np.nan, f0))
    conf = np.nan_to_num(vprob, nan=0.0)
    # pYIN vrací vysokou pravděpodobnost i pro neznělé rámce s nan – vynulovat
    conf = np.where(np.isnan(midi), 0.0, conf)
    return midi, conf
