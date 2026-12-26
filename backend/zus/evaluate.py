"""Hodnocení not po zarovnání.

Zásada: falešný poplach je horší než přehlédnutá chyba. Kdo si měřením není jistý,
dostane stav "uncertain" (šedá), ne chybu.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .align import Alignment
from .explain import explain
from .pitch import HOP_S, PitchTrack
from .refine import refine_midi
from .score import Score

# Úrovně přísnosti. Intonace v centech, rytmus v dobách, tempo jako podíl.
#   tempo_warn    = o kolik se smí lišit tempo jednoho taktu od zbytku nahrávky
#   tempo_ok      = o kolik se smí lišit celé tempo od zadaného, než se to vůbec zmíní
#   warn_min      = kolik drobností v taktu je potřeba, aby byl oranžový celý takt
#   after_hold    = nejhorší hodnocení nástupu po držené notě nebo pauze (dech, frázování); None = bez úlevy
PRESETS: dict[str, dict] = {
    "beginner": {"cents_ok": 30, "cents_err": 45, "rhythm_ok_beat": 0.25, "rhythm_err_beat": 0.35, "tempo_warn": 0.25, "tempo_ok": 0.10, "warn_min": 2, "after_hold": "warn"},
    "advanced": {"cents_ok": 20, "cents_err": 35, "rhythm_ok_beat": 0.18, "rhythm_err_beat": 0.33, "tempo_warn": 0.20, "tempo_ok": 0.10, "warn_min": 2, "after_hold": None},
    "strict": {"cents_ok": 15, "cents_err": 30, "rhythm_ok_beat": 0.12, "rhythm_err_beat": 0.25, "tempo_warn": 0.15, "tempo_ok": 0.05, "warn_min": 1, "after_hold": None},
}
# co se kontroluje a dá se vypnout (thresholds["skip"]):
# správné noty, intonace, rytmus, tempo, čistota hry
CHECKS = ("notes", "pitch", "rhythm", "tempo", "clean")
OTHER_NOTE_CENTS = 75  # bez kontroly intonace: od téhle odchylky je to bližší sousední půltón, tedy jiná nota
DEFAULT_THRESHOLDS = PRESETS["strict"]

CONF_THR = 0.5  # okna s nižší jistotou se ignorují
TRIM = 0.2  # z noty se bere jen stabilní část (bez prvních a posledních 20 %)
MIN_STABLE_FRAMES = 5  # aspoň 50 ms jistých oken, jinak výška "nejistá"
MIN_ERROR_FRAMES = 8  # pro červenou chceme víc důkazů
MAX_SPREAD_CENTS = 70  # IQR uvnitř noty; víc = nestabilní měření
TUNING_MAX_CORRECTION = 60  # nejvíc tolik centů rozladění celého nástroje se odečte
MAX_ESTIMATOR_DISAGREEMENT = 25  # centů mezi CREPE a harmonickým hřebenem
MIN_SILENT_S = 0.25  # tak dlouhé ticho na místě noty = nezahraná
SILENT_DB = -32  # proti hlasitým místům nahrávky
MIN_RHYTHM_ABS_S = 0.05  # pod 50 ms rytmus nikdy nehlásit (přesnost detekce nástupů)

OPEN_STRINGS = {55: "G", 62: "D", 69: "A", 76: "E"}
OPEN_MAX_CENTS = 60  # do téhle odchylky je prázdná struna otázka ladění, ne prstu
STRING_REF_MAX = 40  # nejvíc o tolik se může měřítko pro jednu strunu lišit od celku
HOLD_BEATS = 1.5  # tak dlouhá nota je „držená“

STATUS_RANK = {"ok": 0, "uncertain": -1, "unplayed": -1, "warn": 1, "error": 2, "missing": 2, "extra": 2}
MIN_MATCH_RATIO = 0.5  # méně než polovina not sedí výškou => nejspíš jiná skladba


@dataclass
class NoteEval:
    idx: int
    present: bool = True
    start_f: int = 0
    end_f: int = 0
    cents: float | None = None
    cents_raw: float | None = None
    spread: float | None = None
    n_stable: int = 0
    confidence: float = 0.0
    pitch_status: str = "uncertain"
    rhythm_status: str = "na"
    onset_s: float | None = None
    onset_dev_s: float | None = None
    rhythm_dev_beats: float | None = None
    rhythm_signed: float = 0.0  # > 0 nástup přišel pozdě
    length: tuple[str, float, float] | None = None  # nota trvala jinak: (stav, o kolik dob, > 0 déle)
    rest: tuple[str, float, float] | None = None  # totéž pro pomlku před notou
    onset_supported: bool = False
    wrong_note: bool = False
    after_hold: bool = False
    status: str = "uncertain"
    issues: list[str] = field(default_factory=list)


def _theil_sen(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    if len(x) < 2:
        return 0.0, 1.0
    from scipy.stats import theilslopes

    slope, intercept, _, _ = theilslopes(y, x)
    return float(intercept), float(slope)


def _pitch_stats(track: PitchTrack, s: int, e: int, target: float):
    n = e - s
    if n <= 0:
        return None
    a = s + int(round(n * TRIM))
    b = e - int(round(n * TRIM))
    if b - a < 3:
        a, b = s, e
    m = track.midi[a:b]
    c = track.conf[a:b]
    ok = (c >= CONF_THR) & ~np.isnan(m)
    vals = (m[ok] - target) * 100.0
    if len(vals) == 0:
        return {"n": 0, "stable_len": b - a}
    # oktávová chyba detektoru: složit na nejbližší oktávu
    octave = np.round(vals / 1200.0)
    folded = vals - 1200.0 * octave
    q75, q25 = np.percentile(folded, [75, 25])
    return {
        "n": int(len(vals)),
        "stable_len": b - a,
        "median": float(np.median(folded)),
        "spread": float(q75 - q25),
        "octave_suspect": bool(np.mean(octave != 0) > 0.3),
        "conf": float(np.mean(c[ok])),
    }


def _classify_cents(absc: float, th: dict) -> str:
    if absc <= th["cents_ok"]:
        return "ok"
    if absc <= th["cents_err"]:
        return "warn"
    return "error"


def _classify_rhythm(beats: float, abs_s: float, th: dict) -> str:
    if abs_s < MIN_RHYTHM_ABS_S or beats <= th["rhythm_ok_beat"]:
        return "ok"
    if beats <= th["rhythm_err_beat"]:
        return "warn"
    return "error"


def _string_offsets(notes, evs, applied: float) -> dict[int, float]:
    """Ladění jednotlivých strun proti celku z tónů prázdných strun (aspoň 3 měření, která drží u sebe)."""
    out = {}
    for p in OPEN_STRINGS:
        d = [ev.cents_raw - applied for sn, ev in zip(notes, evs) if ev.present and ev.pitch_status == "pending" and round(sn.midi) == p and abs(ev.cents_raw - applied) <= OPEN_MAX_CENTS]
        if len(d) >= 3 and np.percentile(d, 75) - np.percentile(d, 25) <= 35:
            out[p] = float(np.median(d))
    return out


def _best_cents(midi: float, cents: float, strings: dict[int, float]) -> float:
    """Odchylka podle celku, nebo podle struny, na které se tón obvykle hraje – co vyjde líp.

    Když je jedna struna rozladěná, prsty na ní jsou posunuté s ní."""
    below = [p for p in OPEN_STRINGS if p <= round(midi)]
    ref = strings.get(max(below)) if below else None
    if ref is None:
        return cents
    alt = cents - float(np.clip(ref, -STRING_REF_MAX, STRING_REF_MAX))
    return alt if abs(alt) < abs(cents) else cents


def _czech_name(midi: int) -> str:
    n = ("c", "cis", "d", "es", "e", "f", "fis", "g", "gis", "a", "b", "h")[midi % 12]
    k = midi // 12 - 4
    return n + ("" if k < 1 else "¹²³⁴"[k - 1])


def _tips(notes, evs, strings: dict[int, float], tuning: float, th: dict) -> list[str]:
    """Co stojí za řeč jednou větou místo mnoha obarvených not."""
    if "pitch" in (th.get("skip") or []):
        return []
    tips = []
    if abs(tuning) >= 15:
        tips.append(f"Celé housle jsou naladěné asi o {abs(tuning):.0f} centů {'výš' if tuning > 0 else 'níž'}. Do chyb se to nepočítá.")
    if len(strings) >= 2:
        base = 69 if 69 in strings else min(strings, key=lambda p: abs(strings[p]))
        for p, c in strings.items():
            if p != base and abs(c - strings[base]) >= 12:
                d = c - strings[base]
                tips.append(f"Struna {OPEN_STRINGS[p]} zní proti struně {OPEN_STRINGS[base]} asi o {abs(d):.0f} centů {'výš' if d > 0 else 'níž'}. Dolaď ji, do chyb se to nepočítá.")
    by: dict[int, list[float]] = {}
    for sn, ev in zip(notes, evs):
        if ev.present and ev.cents is not None and ev.pitch_status in ("ok", "warn", "error") and not ev.wrong_note and round(sn.midi) not in OPEN_STRINGS:
            by.setdefault(round(sn.midi), []).append(ev.cents)
    found = []
    for p, c in by.items():
        m = float(np.median(c))
        same = sum(1 for x in c if x * m > 0 and abs(x) >= 0.6 * th["cents_ok"])
        if len(c) >= 4 and abs(m) >= 0.8 * th["cents_ok"] and same >= 0.7 * len(c):
            found.append((abs(m), f"Tón {_czech_name(p)} hraješ pravidelně o něco {'výš' if m > 0 else 'níž'}, asi o {abs(m):.0f} centů ({same}× z {len(c)}). Posuň prst kousek {'dolů' if m > 0 else 'nahoru'}."))
    return tips + [t for _, t in sorted(found, reverse=True)[:3]]


# které prahy patří ke které kontrole; úroveň se dá zvolit u každé zvlášť
LEVEL_KEYS = {
    "pitch": ("cents_ok", "cents_err"),
    "rhythm": ("rhythm_ok_beat", "rhythm_err_beat", "after_hold"),
    "tempo": ("tempo_warn", "tempo_ok"),
}


def mixed_preset(preset: str, levels: dict[str, str]) -> dict:
    """Prahy z úrovně, u vyjmenovaných kontrol z jejich vlastní úrovně."""
    return {**PRESETS[preset], **{k: PRESETS[lv][k] for check, lv in levels.items() for k in LEVEL_KEYS[check]}}


def evaluate(score: Score, track: PitchTrack, al: Alignment, onset_env: np.ndarray, thresholds: dict | None = None, audio_offset_s: float = 0.0, tuning_correction: bool = True, y: np.ndarray | None = None, sr: int = 16000) -> dict:
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    notes = score.notes
    n = len(notes)
    beat_s = score.beat_q * 60.0 / score.tempo_qpm
    evs = [NoteEval(idx=i) for i in range(n)]
    exp_start = np.array([sn.start_s for sn in notes])

    # --- 1. výška + přítomnost ------------------------------------------------
    for i, sn in enumerate(notes):
        ev = evs[i]
        s, e = al.note_frames[i]
        ev.start_f, ev.end_f = s, e
        if al.skipped[i]:
            ev.present = False
            continue
        # ticho na začátku úseku patří k pauze, ne k notě: nástup = první znějící rámec
        v = np.where(track.conf[s:e] >= CONF_THR)[0]
        if len(v):
            s2 = s + max(0, int(v[0]) - 3)
            e2 = s + int(v[-1]) + 1
            if s2 > s:
                ev.start_f = s = s2
            e = max(s + 1, e2)
        st = _pitch_stats(track, s, e, sn.midi)
        if (st is None or st["n"] < 3) and (al.note_frames[i][1] - al.note_frames[i][0]) * HOP_S >= MIN_SILENT_S and np.median(track.rms_db[slice(*al.note_frames[i])]) < SILENT_DB:
            ev.present = False  # na místě noty je ticho: nezazněla
            continue
        if st is None or st["n"] < 3:
            # skoro žádné jisté rámce na místě noty -> nevíme
            ev.pitch_status = "uncertain"
            ev.n_stable = 0 if st is None else st["n"]
            continue
        ev.n_stable = st["n"]
        ev.cents_raw = st["median"]
        ev.spread = st["spread"]
        frac = st["n"] / max(1, st["stable_len"])
        ev.confidence = round(min(1.0, st["n"] / 10.0) * st["conf"] * min(1.0, frac / 0.6), 3)
        reliable = st["n"] >= MIN_STABLE_FRAMES and frac >= 0.4 and st["spread"] <= MAX_SPREAD_CENTS and not st["octave_suspect"]
        if reliable and y is not None:
            # přesná výška z harmonického hřebene; když se dva odhady neshodnou, nevěřit
            L = (e - s) * HOP_S
            fine = refine_midi(y, sr, s * HOP_S + TRIM * L, e * HOP_S - TRIM * L, sn.midi + st["median"] / 100.0)
            if fine is None or abs((fine - sn.midi) * 100.0 - st["median"]) > MAX_ESTIMATOR_DISAGREEMENT:
                reliable = False
            else:
                ev.cents_raw = (fine - sn.midi) * 100.0
        ev.pitch_status = "pending" if reliable else "uncertain"
        if abs(st["median"]) > 100:
            ev.wrong_note = True

    # krátká nota s výškou sousední noty = DP si „půjčilo“ rámce souseda, nota chybí
    for i, sn in enumerate(notes):
        ev = evs[i]
        if not ev.present or ev.cents_raw is None or abs(ev.cents_raw) < 60:
            continue
        dur = (ev.end_f - ev.start_f) * HOP_S
        if dur >= 0.6 * sn.dur_s:
            continue
        played = sn.midi + ev.cents_raw / 100.0
        for j in (i - 1, i + 1):
            if 0 <= j < n and evs[j].present and evs[j].cents_raw is not None:
                pj = notes[j].midi + evs[j].cents_raw / 100.0
                if abs(played - pj) < 0.4:
                    ev.present = False
                    ev.cents_raw = None
                    ev.pitch_status = "na"
                    ev.wrong_note = False
                    if j == i + 1:  # rámce patří následující notě
                        evs[j].start_f = min(evs[j].start_f, ev.start_f)
                    break

    # --- 2. globální tempo z hrubých nástupů -----------------------------------
    for i, ev in enumerate(evs):
        if ev.end_f > ev.start_f:
            ev.onset_s = ev.start_f * HOP_S
    cand = [i for i, ev in enumerate(evs) if ev.onset_s is not None and ev.n_stable >= 3 and not ev.wrong_note]
    if len(cand) >= 2:
        a0, b0 = _theil_sen(exp_start[cand], np.array([evs[i].onset_s for i in cand]))
    else:
        a0, b0 = 0.0, 1.0
    b0 = float(np.clip(b0, 0.33, 3.0))

    # --- 3. vynechané noty: rozhodlo zarovnání (přeskok v DP) ------------------
    # vynechaná nota + „něco navíc“ hned vedle = zahraná špatná nota
    used_extra: set[int] = set()
    extras_info = []
    for k, (after, s, e) in enumerate(al.extra_segments):
        extras_info.append((k, after, s, e, _extra_stats(track, s, e)))
    for i, ev in enumerate(evs):
        if ev.present:
            continue
        for k, after, s, e, st in extras_info:
            if k in used_extra or st is None:
                continue
            if after in (i - 1, i) and st["n"] >= MIN_STABLE_FRAMES:
                used_extra.add(k)
                ev.present = True
                ev.start_f, ev.end_f = s, e
                ev.onset_s = s * HOP_S
                ev.cents_raw = (st["median_midi"] - notes[i].midi) * 100.0
                ev.n_stable = st["n"]
                ev.spread = st["spread"]
                ev.confidence = round(min(1.0, st["n"] / 10.0) * st["conf"], 3)
                ev.wrong_note = True
                ev.pitch_status = "pending" if st["spread"] <= MAX_SPREAD_CENTS else "uncertain"
                break

    # jeden úsek = správný tón a po něm jiný: ten druhý patří chybějící notě za ním
    for i in range(n - 1):
        if evs[i].present and not evs[i + 1].present:
            _split_wrong(evs, notes, track, i)

    # --- 4. ladění nástroje ----------------------------------------------------
    # Odečítá se plynule až do meze. (Dřív se nad 25 c neodečetlo nic a housle
    # naladěné o 26 c níž měly falešně skoro každý tón.)
    raw = np.array([ev.cents_raw for ev in evs if ev.present and ev.pitch_status == "pending" and abs(ev.cents_raw) < 100])
    tuning = float(np.median(raw)) if len(raw) >= 5 else 0.0
    near = raw[np.abs(raw - tuning) < 50] if len(raw) >= 5 else raw
    if len(near) >= 5:
        tuning = float(np.median(near))
    applied = float(np.clip(tuning, -TUNING_MAX_CORRECTION, TUNING_MAX_CORRECTION)) if tuning_correction else 0.0

    strings = _string_offsets(notes, evs, applied)
    for ev in evs:
        if not ev.present:
            ev.pitch_status = "na"
            continue
        if ev.cents_raw is not None:
            ev.cents = _best_cents(notes[ev.idx].midi, ev.cents_raw - applied, strings)
        if ev.pitch_status == "pending":
            stt = _classify_cents(abs(ev.cents), th)
            if round(notes[ev.idx].midi) in OPEN_STRINGS and abs(ev.cents_raw - applied) <= OPEN_MAX_CENTS:
                stt = "ok"  # prázdnou strunu prstem neopravíš, patří do tipu na ladění
            if stt == "error" and ev.n_stable < MIN_ERROR_FRAMES:
                stt = "warn"  # málo důkazů na červenou
            ev.pitch_status = stt

    # --- 5. rytmus po korekci na tempo -------------------------------------
    present_idx = [i for i, ev in enumerate(evs) if ev.present and ev.onset_s is not None]
    for j, i in enumerate(present_idx):
        prev = present_idx[j - 1] if j > 0 else None
        nxt = present_idx[j + 1] if j + 1 < len(present_idx) else None
        _refine_onset(evs, notes, track, onset_env, i, prev, nxt)

    rel = [i for i in present_idx if evs[i].onset_supported and not evs[i].wrong_note]
    if len(rel) >= 2:
        a_g, b_g = _theil_sen(exp_start[rel], np.array([evs[i].onset_s for i in rel]))
        b_g = float(np.clip(b_g, 0.33, 3.0))
    else:
        a_g, b_g = a0, b0
    win = max(4 * beat_s, 2 * (score.measures[0]["dur_q"] * 60.0 / score.tempo_qpm) if score.measures else 4 * beat_s)

    slip = 0.0  # poslední nahlášené zaváhání (> 0 pozdě), dokud se hra nesrovná
    for j, i in enumerate(present_idx):
        ev = evs[i]
        if j == 0:
            ev.rhythm_status = "na"  # první nota je kotva
            continue
        prev = present_idx[j - 1]
        neigh = [k for k in rel if k != i and abs(exp_start[k] - exp_start[i]) <= win]
        # lokální tempo = medián poměrů sousedních intervalů (skok v čase po vynechané
        # notě ovlivní jen jeden interval, regresní přímku by rozbil)
        ratios = []
        for k0, k1 in zip(neigh[:-1], neigh[1:]):
            de = exp_start[k1] - exp_start[k0]
            if k1 == k0 + 1 and de > 0:
                ratios.append((evs[k1].onset_s - evs[k0].onset_s) / de)
        b_l = float(np.median(ratios)) if len(ratios) >= 3 else b_g
        if not (0.33 < b_l < 3.0):
            b_l = b_g
        if len(neigh) >= 3:
            a_l = float(np.median([evs[k].onset_s - b_l * exp_start[k] for k in neigh]))
        else:
            a_l = a_g + (b_g - b_l) * exp_start[i]
        dev_abs = ev.onset_s - (a_l + b_l * exp_start[i])
        dev_ioi = (ev.onset_s - evs[prev].onset_s) - b_l * (exp_start[i] - exp_start[prev])
        mag = min(abs(dev_abs), abs(dev_ioi))
        ev.onset_dev_s = dev_abs
        ev.rhythm_dev_beats = mag / (beat_s * b_l)
        ev.rhythm_signed = dev_ioi
        # po vynechané nebo špatné notě je nástup posunutý strukturálně, ne rytmicky
        if not ev.onset_supported or prev != i - 1 or evs[prev].wrong_note or ev.wrong_note:
            ev.rhythm_status = "uncertain"
            continue
        stt = _classify_rhythm(ev.rhythm_dev_beats, mag, th)
        if stt != "ok" and dev_abs * dev_ioi < 0 and slip * dev_ioi < 0:
            stt = "ok"  # jen dohání předchozí zaváhání, to už je nahlášené
        elif stt != "ok" and i >= 2 and not evs[i - 2].present and round(notes[i - 1].midi) == round(notes[i].midi):
            ev.rhythm_status = "uncertain"  # hranice stejných tónů po vynechané notě se nedá poznat
            continue
        cap = th.get("after_hold")
        if stt != "ok" and cap and exp_start[i] - exp_start[prev] >= (HOLD_BEATS - 0.01) * beat_s:
            ev.after_hold = cap != "ok"
            stt = cap
        ev.rhythm_status = stt
        if stt != "ok":
            slip = ev.rhythm_signed
        elif abs(dev_abs) <= th["rhythm_ok_beat"] * beat_s * b_l:
            slip = 0.0  # zpátky v rytmu

    # --- 6. navíc zahrané noty -------------------------------------------------
    extra_out = []
    for k, after, s, e, st in extras_info:
        if k in used_extra or st is None:
            continue
        if not _is_real_extra(st):
            continue
        neighbours = [notes[x].midi for x in (after, after + 1) if 0 <= x < n]
        if any(abs(st["median_midi"] - nm) < 0.8 for nm in neighbours):
            continue  # jen pokračování sousední noty
        if any(0 <= x < n and evs[x].wrong_note and evs[x].cents_raw is not None and abs(st["median_midi"] - notes[x].midi - evs[x].cents_raw / 100.0) < 0.6 for x in (after, after + 1)):
            continue  # pokračování špatného tónu, který už je nahlášený
        extra_out.append({"after": after, "start_f": s, "end_f": e, "midi": st["median_midi"], "conf": st["conf"]})
        # nota po navíc zahrané nemá spolehlivý rytmus
        if after + 1 < n and evs[after + 1].rhythm_status in ("warn", "error"):
            evs[after + 1].rhythm_status = "uncertain"

    _blame_length(notes, evs)

    # --- 7. celkový stav noty -----------------------------------------------
    skip = th.get("skip") or []
    heard = [ev.pitch_status for ev in evs]  # než se vypnuté kontroly schovají
    for ev in evs:
        if "pitch" in skip and "notes" not in skip and ev.pitch_status == "error" and ev.cents is not None and abs(ev.cents) >= OTHER_NOTE_CENTS:
            ev.wrong_note = True
        if "pitch" in skip and ev.pitch_status in ("warn", "error") and not ev.wrong_note:
            ev.pitch_status = "ok"  # intonace se nehodnotí, úplně jiný tón ale ano
        if "notes" in skip and ev.wrong_note:
            ev.wrong_note, ev.pitch_status = False, "uncertain"  # u jiného tónu nejde soudit ani intonaci
        if "rhythm" in skip:
            ev.rhythm_status, ev.length, ev.rest = "na", None, None
    if "notes" in skip:
        extra_out = []
    for ev in evs:
        if not ev.present:
            ev.status = "uncertain" if "notes" in skip else "missing"
            continue
        comps = [c for c in (ev.pitch_status, ev.rhythm_status) if c in ("ok", "warn", "error")]
        if ev.wrong_note and ev.pitch_status == "error":
            ev.status = "error"
        elif not comps or ev.pitch_status == "uncertain":
            # bez spolehlivé výšky nehlásíme ani rytmus jako chybu
            ev.status = "uncertain" if not any(c in ("warn", "error") for c in comps) else "warn"
        else:
            ev.status = max(comps, key=lambda c: STATUS_RANK[c])

    # --- 8. nedohráno / nezačato: vynechané noty na konci a na začátku -----------
    present_any = [i for i, ev in enumerate(evs) if ev.present]
    if present_any:
        for i in range(0, present_any[0]):
            evs[i].status = "unplayed"
        for i in range(present_any[-1] + 1, n):
            evs[i].status = "unplayed"
    # extra noty za koncem nahrávky nemají smysl
    if present_any:
        extra_out = [x for x in extra_out if present_any[0] - 1 <= x["after"] <= present_any[-1]]

    # --- 9. hraje vůbec tuhle skladbu? -------------------------------------------
    measured = [p for ev, p in zip(evs, heard) if ev.status != "unplayed" and (p in ("ok", "warn", "error") or not ev.present)]
    good = [p for p in measured if p in ("ok", "warn")]
    mismatch = len(measured) >= 4 and len(good) / len(measured) < MIN_MATCH_RATIO
    if mismatch:
        # nehodnotit: noty se nedají spolehlivě přiřadit, chyby by byly plané
        for ev in evs:
            ev.status = "uncertain" if ev.status != "unplayed" else ev.status
        extra_out = []

    out = _build_output(score, track, evs, extra_out, th, a_g, b_g, applied, tuning, audio_offset_s)
    out["match_ratio"] = round(len(good) / len(measured), 3) if measured else None
    out["mismatch"] = mismatch
    out["checks"] = [c for c in CHECKS if c not in skip]
    out["summary"]["tips"] = [] if mismatch else _tips(notes, evs, strings, tuning, th)
    if not mismatch:
        explain(score, track, evs, extra_out, out, applied, beat_s * b_g, th, audio_offset_s)
    if mismatch:
        out["summary"]["text"] = "nahrávka neodpovídá zadaným notám – je to správná skladba a správné tempo?"
        out["summary"]["measures_to_fix"] = 0
        out["summary"]["measures_warn"] = 0
        out["clean"] = []
    return out


def _blame_length(notes, evs) -> None:
    """Přesune rytmickou chybu z nástupu na místo, kde vznikla.

    Když nota přijde pozdě, pokazila se ta před ní: trvala moc dlouho. Chyba tedy patří jí
    (nebo pomlce mezi nimi) a další nota, která sama trvá správně, zůstává v pořádku."""
    onset = [(ev.rhythm_status, ev.rhythm_dev_beats, ev.rhythm_signed, ev.after_hold) for ev in evs]
    for ev in evs:
        ev.rhythm_status, ev.rhythm_dev_beats, ev.after_hold = "na", None, False
    for i in range(1, len(evs)):
        status, beats, signed, held = onset[i]
        p = i - 1
        flagged = status in ("warn", "error")
        if flagged and notes[i].start_s - (notes[p].start_s + notes[p].dur_s) > 0.02:
            evs[i].rest = (status, beats, signed)
            status, flagged = "ok", False  # nota před pomlkou za to nemůže
        if evs[p].present:
            evs[p].rhythm_status, evs[p].rhythm_dev_beats, evs[p].after_hold = status, beats, held and flagged
            if flagged:
                evs[p].length = (status, beats, signed)
    for ev in evs:
        if ev.rest and STATUS_RANK[ev.rest[0]] > STATUS_RANK.get(ev.rhythm_status, 0):
            ev.rhythm_status, ev.rhythm_dev_beats = ev.rest[:2]


def _split_wrong(evs, notes, track: PitchTrack, i: int) -> None:
    """Zarovnání dalo notě i i tón, který zazněl místo následující noty; rozdělí je."""
    ev, nx = evs[i], evs[i + 1]
    s, e = ev.start_f, ev.end_f
    ok = (track.conf[s:e] >= CONF_THR) & ~np.isnan(track.midi[s:e])
    near = ok & (np.abs(track.midi[s:e] - notes[i].midi) < 0.6)
    if near.sum() < MIN_STABLE_FRAMES:
        return
    cut = int(np.flatnonzero(near)[-1]) + 1
    rest = _extra_stats(track, s + cut, e)
    if rest is None or rest["n"] < MIN_ERROR_FRAMES or rest["spread"] > 60 or abs(rest["median_midi"] - notes[i].midi) < 0.7 or abs(rest["median_midi"] - notes[i + 1].midi) < 0.7:
        return
    st = _pitch_stats(track, s, s + cut, notes[i].midi)
    ev.end_f, ev.cents_raw, ev.spread, ev.n_stable, ev.wrong_note = s + cut, st["median"], st["spread"], st["n"], False
    ev.pitch_status = "pending" if st["spread"] <= MAX_SPREAD_CENTS else "uncertain"
    nx.present, nx.wrong_note, nx.pitch_status = True, True, "pending"
    nx.start_f, nx.end_f, nx.onset_s = s + cut, e, (s + cut) * HOP_S
    nx.cents_raw = (rest["median_midi"] - notes[i + 1].midi) * 100.0
    nx.n_stable, nx.spread, nx.confidence = rest["n"], rest["spread"], round(rest["conf"], 3)


LOOKAHEAD_PEAK = 8


def _attack_start(track: PitchTrack, peak: int, lo: int) -> int:
    """Začátek nasazení před špičkou toku: konec poklesu hlasitosti (nejvýš 100 ms zpět)."""
    a = max(lo, peak - 10)
    if a >= peak:
        return peak
    seg = track.rms_db[a : peak + 1]
    k = int(np.argmin(seg))
    if seg[-1] - seg[k] >= 3.0:
        return a + k + 1
    return max(a, peak - 3)


def _played_midi(ev: NoteEval, sn) -> float | None:
    return None if ev.cents_raw is None else sn.midi + ev.cents_raw / 100.0


def _refine_onset(evs, notes, track: PitchTrack, env: np.ndarray, i: int, prev: int | None, nxt: int | None) -> None:
    """Zpřesní nástup noty i a rozhodne, jestli mu jde věřit.

    Hledá se v okně kolem hranice ze zarovnání. Důkazy:
      - špička obálky nástupů (nasazení smyčcem),
      - přechod výšky mezi skutečně zahranými tóny předchozí a této noty.
    Nástupu se věří, jen když je jednoznačný.
    """
    ev = evs[i]
    b = ev.start_f
    if prev is None:
        seg = env[max(0, b - 3) : b + LOOKAHEAD_PEAK + 4]
        ev.onset_supported = bool(len(seg) and np.max(seg) >= 0.3)
        return
    pv = evs[prev]
    prev_len = b - pv.start_f
    this_len = ev.end_f - b
    w = int(max(3, min(0.45 * prev_len, 0.45 * this_len, 25)))
    lo, hi = max(pv.start_f + 2, b - w), min(ev.end_f - 2, b + w)
    if hi <= lo:
        ev.onset_supported = False
        return
    hi = min(ev.end_f - 2, hi + LOOKAHEAD_PEAK)  # špička toku je až za začátkem tónu
    seg = env[lo : hi + 1]
    # lokální maxima
    peaks = [lo + k for k in range(len(seg)) if seg[k] >= 0.25 and seg[k] == seg[max(0, k - 3) : k + 4].max()]

    # přechod výšky mezi zahranými tóny
    tc = None
    pm, tm = _played_midi(pv, notes[prev]), _played_midi(ev, notes[i])
    if pm is not None and tm is not None and abs(pm - tm) >= 0.4 and not pv.wrong_note and not ev.wrong_note:
        mid = 0.5 * (pm + tm)
        m = track.midi[lo : hi + 1]
        c = track.conf[lo : hi + 1]
        side = np.where((c >= CONF_THR) & ~np.isnan(m), np.sign((m - mid) * (tm - pm)), 0.0)
        # první rámec, od kterého je výška (skoro) stále na straně nové noty
        for k in range(len(side)):
            rest = side[k:]
            v = rest[rest != 0]
            if len(v) >= 3 and np.mean(v > 0) >= 0.85 and side[k] > 0:
                tc = lo + k
                break

    if tc is not None:
        near = [p for p in peaks if -6 <= p - tc <= 12]  # špička toku je při/za změnou výšky
        if near:
            best = max(near, key=lambda p: env[p])
            ev.start_f = min(_attack_start(track, best, pv.start_f + 2), tc)
        else:
            ev.start_f = tc
        ev.onset_supported = True
    elif peaks:
        strongest = max(peaks, key=lambda p: env[p])
        others = [env[p] for p in peaks if abs(p - strongest) > 4]
        # opakovaná nota: věřit jen jednoznačné špičce
        if env[strongest] >= 0.35 and (not others or max(others) < 0.6 * env[strongest]):
            ev.start_f = _attack_start(track, strongest, pv.start_f + 2)
            ev.onset_supported = True
        else:
            ev.onset_supported = False
    else:
        ev.onset_supported = False
    if ev.start_f != b:
        pv.end_f = min(pv.end_f, ev.start_f) if ev.start_f > pv.start_f else pv.end_f
    ev.onset_s = ev.start_f * HOP_S


def _extra_stats(track: PitchTrack, s: int, e: int):
    m = track.midi[s:e]
    c = track.conf[s:e]
    ok = (c >= CONF_THR) & ~np.isnan(m)
    if ok.sum() < 3:
        return None
    v = m[ok]
    q75, q25 = np.percentile(v * 100, [75, 25])
    return {"n": int(ok.sum()), "median_midi": float(np.median(v)), "spread": float(q75 - q25), "conf": float(np.mean(c[ok]))}


def _is_real_extra(st) -> bool:
    return st is not None and st["n"] >= 8 and st["conf"] >= 0.6 and st["spread"] <= 60


def _peak_near(env: np.ndarray, r: int) -> np.ndarray:
    from scipy.ndimage import maximum_filter1d

    return maximum_filter1d(env, size=2 * r + 1)


MIDI_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def midi_name(m: float) -> str:
    r = int(round(m))
    return f"{MIDI_NAMES[r % 12]}{r // 12 - 1}"


def _build_output(score, track, evs, extras, th, a_g, b_g, applied, tuning, off) -> dict:
    notes = score.notes
    expected_bpm = score.tempo_qpm / score.beat_q
    played_bpm = expected_bpm / b_g if b_g > 0 else None

    def ms(sec):
        return None if sec is None else int(round((sec + off) * 1000))

    out_notes = []
    for sn, ev in zip(notes, evs):
        out_notes.append(
            {
                "kind": "note",
                "idx": sn.idx,
                "measure": sn.measure,
                "measure_idx": sn.measure_idx,
                "note_index": sn.note_index,
                "tied": [list(t) for t in sn.tied],
                "expected_pitch": sn.name,
                "expected_midi": sn.midi,
                "expected_onset_ms": ms(a_g + b_g * sn.start_s),
                "cents": None if ev.cents is None else round(ev.cents, 1),
                "onset_ms": ms(ev.onset_s) if ev.present else None,
                "end_ms": ms(ev.end_f * HOP_S) if ev.present else None,
                "onset_dev_ms": None if ev.onset_dev_s is None else int(round(ev.onset_dev_s * 1000)),
                "rhythm_dev_beats": None if ev.rhythm_dev_beats is None else round(ev.rhythm_dev_beats, 3),
                "status": ev.status,
                "pitch_status": ev.pitch_status,
                "rhythm_status": ev.rhythm_status,
                "wrong_note": ev.wrong_note,
                "confidence": round(ev.confidence, 2),
            }
        )
    for ex in extras:
        after = ex["after"]
        ref = notes[max(0, after)]
        out_notes.append(
            {
                "kind": "extra",
                "after_idx": after,
                "measure": ref.measure,
                "measure_idx": ref.measure_idx,
                "note_index": ref.note_index,
                "played_pitch": midi_name(ex["midi"]),
                "played_midi": round(ex["midi"], 2),
                "onset_ms": ms(ex["start_f"] * HOP_S),
                "end_ms": ms(ex["end_f"] * HOP_S),
                "status": "extra",
                "confidence": round(ex["conf"], 2),
            }
        )

    # --- takty ---------------------------------------------------------------
    sec_per_q = 60.0 / score.tempo_qpm
    measures = []
    by_m: dict[int, list] = {}
    for sn, ev in zip(notes, evs):
        by_m.setdefault(sn.measure_idx, []).append((sn, ev))
    extras_by_m: dict[int, int] = {}
    for x in out_notes:
        if x["kind"] == "extra":
            extras_by_m[x["measure_idx"]] = extras_by_m.get(x["measure_idx"], 0) + 1

    for m in score.measures:
        mi = m["measure_idx"]
        items = by_m.get(mi, [])
        exp_t0 = a_g + b_g * m["start_q"] * sec_per_q
        exp_t1 = a_g + b_g * (m["start_q"] + m["dur_q"]) * sec_per_q
        present = [(sn, ev) for sn, ev in items if ev.present and ev.onset_s is not None]
        t0 = present[0][1].onset_s - (present[0][0].start_q - m["start_q"]) * sec_per_q * b_g if present else exp_t0
        counts = {k: 0 for k in ("ok", "warn", "error", "missing", "uncertain", "extra", "unplayed")}
        for _, ev in items:
            counts[ev.status] += 1
        counts["extra"] = extras_by_m.get(mi, 0)
        measures.append({"measure": m["measure"], "measure_idx": mi, "_t0": max(0.0, t0), "_exp_t1": exp_t1, "counts": counts, "_present": present})

    for k, m in enumerate(measures):
        t1 = measures[k + 1]["_t0"] if k + 1 < len(measures) else max([ev.end_f * HOP_S for _, ev in m["_present"]] + [m["_exp_t1"]])
        if t1 <= m["_t0"]:
            t1 = m["_t0"] + 0.5
        m["start_ms"] = ms(m["_t0"])
        m["end_ms"] = ms(t1)

    # tempo po taktech: sklon nástupů v taktu + první nota dalšího taktu
    flat = [(sn, ev) for sn, ev in zip(notes, evs) if ev.present and ev.onset_s is not None and ev.onset_supported and not ev.wrong_note]
    for k, m in enumerate(measures):
        mi = m["measure_idx"]
        pts = [(sn.start_s, ev.onset_s) for sn, ev in flat if sn.measure_idx == mi]
        nxt = [(sn.start_s, ev.onset_s) for sn, ev in flat if sn.measure_idx == mi + 1][:1]
        pts = pts + nxt
        m["tempo_bpm"] = None
        m["tempo_flag"] = None
        c = m["counts"]
        held = any(ev.after_hold for sn, ev in zip(notes, evs) if sn.measure_idx in (mi, mi + 1))
        structural = held or c["missing"] or c["extra"] or any(ev.wrong_note for sn, ev in zip(notes, evs) if sn.measure_idx == mi)
        if len(pts) >= 3:
            x = np.array([p[0] for p in pts])
            y = np.array([p[1] for p in pts])
            if x.max() - x.min() >= 1.5 * score.beat_q * sec_per_q:
                _, b_m = _theil_sen(x, y)
                if b_m > 0:
                    bpm = expected_bpm / b_m
                    m["tempo_bpm"] = round(bpm, 1)
                    rel = bpm / played_bpm - 1.0 if played_bpm else 0.0
                    # takt s vynechanou / navíc notou je kratší/delší strukturálně, je už červený
                    # jedno zaváhání není jiné tempo: musí být odchýlená většina tónů a žádná rytmická chyba
                    steps = [((y1 - y0) / (x1 - x0) / b_g - 1.0) * (-1 if rel > 0 else 1) for (x0, y0), (x1, y1) in zip(pts[:-1], pts[1:]) if x1 > x0]
                    steady = np.mean([q > 0.5 * th["tempo_warn"] for q in steps]) >= 0.65
                    slipped = any(ev.rhythm_status in ("warn", "error") for sn, ev in [*by_m.get(mi - 1, [])[-1:], *by_m.get(mi, [])])
                    if abs(rel) > th["tempo_warn"] and steady and not slipped and not structural and "tempo" not in (th.get("skip") or []):
                        m["tempo_flag"] = "faster" if rel > 0 else "slower"

    to_fix = 0
    warn_m = 0
    for m in measures:
        c = m["counts"]
        issues = []
        if c["missing"]:
            issues.append(f"{c['missing']}× vynechaná nota")
        if c["extra"]:
            issues.append(f"{c['extra']}× nota navíc")
        n_pitch_err = n_pitch_warn = n_r_err = n_r_warn = n_wrong = n_hold = 0
        for sn, ev in [(sn, ev) for sn, ev in zip(notes, evs) if sn.measure_idx == m["measure_idx"]]:
            if ev.wrong_note and ev.pitch_status == "error":
                n_wrong += 1
            elif ev.pitch_status == "error":
                n_pitch_err += 1
            elif ev.pitch_status == "warn":
                n_pitch_warn += 1
            if ev.rhythm_status == "error":
                n_r_err += 1
            elif ev.rhythm_status == "warn" and ev.after_hold:
                n_hold += 1
            elif ev.rhythm_status == "warn":
                n_r_warn += 1
        if n_wrong:
            issues.append(f"{n_wrong}× špatná nota")
        if n_pitch_err:
            issues.append(f"{n_pitch_err}× falešně")
        if n_pitch_warn:
            issues.append(f"{n_pitch_warn}× intonace pozor")
        if n_r_err:
            issues.append(f"{n_r_err}× rytmus")
        if n_r_warn:
            issues.append(f"{n_r_warn}× rytmus pozor")
        if n_hold:
            issues.append(f"{n_hold}× jinak dlouhá držená nota")
        if m["tempo_flag"]:
            issues.append("zrychlení" if m["tempo_flag"] == "faster" else "zpomalení")

        total = sum(c[k] for k in ("ok", "warn", "error", "missing", "uncertain"))
        if c["unplayed"] and not total:
            issues = ["nezahráno"]
            st = "uncertain"
        elif c["error"] or c["missing"] or c["extra"]:
            st = "error"
        elif c["warn"] >= th.get("warn_min", 1) or m["tempo_flag"]:
            st = "warn"
        elif total and c["uncertain"] / total > 0.5:
            st = "uncertain"
        else:
            st = "ok"
        m["status"] = st
        m["issues"] = issues
        if st == "error":
            to_fix += 1
        elif st == "warn":
            warn_m += 1
        for key in ("_t0", "_exp_t1", "_present"):
            m.pop(key, None)

    parts = []
    parts.append(f"{to_fix} {_plural(to_fix, 'takt', 'takty', 'taktů')} k opravě" if to_fix else "žádný takt k opravě")
    if warn_m:
        parts.append(f"{warn_m} {_plural(warn_m, 'takt', 'takty', 'taktů')} s drobnostmi")
    tempo_text = None
    if played_bpm:
        rel = played_bpm / expected_bpm - 1.0
        if abs(rel) > th.get("tempo_ok", 0.05) and "tempo" not in (th.get("skip") or []):
            tempo_text = f"tempo o {abs(rel) * 100:.0f} % {'pomalejší' if rel < 0 else 'rychlejší'}"
            parts.append(tempo_text)
    unplayed_m = [m for m in measures if m["issues"] == ["nezahráno"]]
    if unplayed_m:
        played_m = [m for m in measures if m["issues"] != ["nezahráno"]]
        if played_m and unplayed_m[-1]["measure_idx"] == measures[-1]["measure_idx"]:
            parts.append(f"nahráno jen do taktu {played_m[-1]['measure']}")
        elif played_m:
            parts.append(f"nahráno od taktu {played_m[0]['measure']}")
    n_unc = sum(1 for ev in evs if ev.status == "uncertain")
    if notes and n_unc / len(notes) > 0.3:
        parts.append(f"{n_unc} not se nepodařilo spolehlivě změřit")

    status_counts = {k: sum(1 for x in out_notes if x["status"] == k) for k in ("ok", "warn", "error", "missing", "extra", "uncertain", "unplayed")}
    return {
        "version": 1,
        "pitch_backend": track.backend,
        "tempo": {
            "expected_bpm": round(expected_bpm, 1),
            "played_bpm": None if played_bpm is None else round(played_bpm, 1),
            "ratio": None if played_bpm is None else round(played_bpm / expected_bpm, 3),
            "text": f"hráno v tempu {played_bpm:.0f} místo {expected_bpm:.0f}" if played_bpm else None,
        },
        "tuning": {"offset_cents": round(tuning, 1), "applied_cents": round(applied, 1)},
        "thresholds": th,
        "notes": out_notes,
        "measures": measures,
        "summary": {
            "text": ", ".join(parts),
            "measures_to_fix": to_fix,
            "measures_warn": warn_m,
            "measures_played": len(measures) - len(unplayed_m),
            "status_counts": status_counts,
            "tempo_text": tempo_text,
        },
    }


def _plural(n, one, few, many):
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many
