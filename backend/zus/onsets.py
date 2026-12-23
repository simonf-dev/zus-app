"""Nástupy not. Housle mají měkké nasazení, energie sama nestačí:
kombinujeme spektrální tok (superflux, potlačí vibrato) a pokles hlasitosti při změně smyčce.
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import maximum_filter1d


def onset_envelope(y: np.ndarray, sr: int, hop: int, n_frames: int, rms_db: np.ndarray) -> np.ndarray:
    """Vrací sílu nástupu 0..1 pro každý rámec (po 10 ms)."""
    import librosa

    S = np.abs(librosa.stft(y, n_fft=1024, hop_length=hop, center=True))
    mel = librosa.feature.melspectrogram(S=S**2, sr=sr, n_mels=96, fmin=150, fmax=7000)
    flux = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=sr, hop_length=hop, lag=2, max_size=3)
    flux = _fit(flux, n_frames)
    flux = flux / (np.percentile(flux, 99) + 1e-9)

    # nové nasazení smyčcem: hlasitost roste a posledních 80 ms byl pokles
    prev_min = np.full_like(rms_db, np.inf)
    for k in range(1, 9):
        prev_min[k:] = np.minimum(prev_min[k:], rms_db[:-k])
    prev_min[0] = rms_db[0]
    rise = np.clip(rms_db - prev_min, 0, 30)
    slope = np.diff(rms_db, prepend=rms_db[0])
    dip = np.where((slope > 0.5) & (rms_db > -40), rise, 0.0)
    dip = dip / (np.percentile(dip, 99.5) + 1e-9)

    env = np.clip(np.maximum(flux, 0.7 * dip), 0, 1)
    # řídké: jen lokální maxima (±40 ms) mají plnou sílu
    peaks = env >= maximum_filter1d(env, size=9)
    env = np.where(peaks, env, 0.25 * env)
    return env


def _fit(a: np.ndarray, n: int) -> np.ndarray:
    if len(a) >= n:
        return a[:n]
    return np.pad(a, (0, n - len(a)))
