"""Příprava zvuku: mono 16 kHz, normalizace, ořez ticha.

Časy se ve výsledku vždy vztahují k původní nahrávce (kvůli přehrávání úseků),
proto si pamatujeme, kolik se ořízlo na začátku.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from dataclasses import dataclass

import numpy as np
import soundfile as sf

SR = 16000


@dataclass
class Audio:
    y: np.ndarray  # mono float32, SR, ořezané
    sr: int
    offset_s: float  # kolik se ořízlo na začátku
    original_duration_s: float


def _ffmpeg_exe() -> str:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def decode(path: str) -> np.ndarray:
    """Dekóduje libovolný formát (wav, webm/opus, m4a, ogg) do mono 16 kHz."""
    try:
        y, sr = sf.read(path, dtype="float32", always_2d=True)
        y = y.mean(axis=1)
        if sr != SR:
            import librosa

            y = librosa.resample(y, orig_sr=sr, target_sr=SR, res_type="soxr_hq")
        return y.astype(np.float32)
    except Exception:
        pass
    # webm/opus z prohlížeče apod. -> přes ffmpeg
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "a.wav")
        subprocess.run(
            [_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", path, "-ac", "1", "-ar", str(SR), "-f", "wav", out],
            check=True,
        )
        y, _ = sf.read(out, dtype="float32")
    return y.astype(np.float32)


def prepare(path: str, trim_db: float = 40.0) -> Audio:
    y = decode(path)
    original = len(y) / SR
    if len(y) == 0:
        return Audio(y=y, sr=SR, offset_s=0.0, original_duration_s=0.0)
    y = y - float(np.mean(y))  # DC offset

    # ořez ticha: rámce 20 ms, práh relativně k hlasitému percentilu (ne k maximu – rána/klik by ho rozhodil)
    hop = SR // 50
    n = len(y) // hop
    if n > 0:
        rms = np.sqrt(np.mean(y[: n * hop].reshape(n, hop) ** 2, axis=1) + 1e-12)
        ref = np.percentile(rms, 95)
        active = np.where(20 * np.log10(rms / (ref + 1e-12) + 1e-12) > -trim_db)[0]
        if len(active):
            start = max(0, (active[0] - 5) * hop)  # 100 ms rezerva
            end = min(len(y), (active[-1] + 6) * hop)
        else:
            start, end = 0, len(y)
    else:
        start, end = 0, len(y)
    y = y[start:end]

    # normalizace hlasitosti podle 99. percentilu amplitudy (odolné proti špičkám)
    p = np.percentile(np.abs(y), 99.5) if len(y) else 0.0
    if p > 1e-6:
        y = np.clip(y * (0.5 / p), -1.0, 1.0)
    return Audio(y=y.astype(np.float32), sr=SR, offset_s=start / SR, original_duration_s=original)


def transcode_for_playback(src: str, dst: str) -> None:
    """Převod pro přehrávání v prohlížeči: AAC v m4a s indexem na začátku.

    Webm z MediaRecorderu nemá délku ani index, přeskočení na začátek taktu
    (hlavně v Safari) pak nefunguje spolehlivě.
    """
    tmp = dst + ".part.m4a"
    subprocess.run(
        [_ffmpeg_exe(), "-nostdin", "-loglevel", "error", "-y", "-i", src, "-vn", "-ac", "1", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", tmp],
        check=True,
    )
    os.replace(tmp, dst)
