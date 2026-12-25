"""Slovní popis chyb: která nota, co zaznělo místo ní, jestli přišla brzy nebo pozdě a proč.

Kromě chyb z evaluate.py hledá i věci mezi tóny („čistota hry“): krátce zavadí o jiný tón,
sjezd prstu mezi notami a nechtěnou mezeru. Ty barvu not ani taktů nemění: na skutečném
hraní se dají snadno splést s dvojhmatem nebo dozvukem, tak se jen ukážou zvlášť.
"""

from __future__ import annotations

import re

import numpy as np

from .pitch import HOP_S, PitchTrack

CONF_THR = 0.5
GRAZE_CONF = 0.6
GRAZE_FRAMES = 6  # 60 ms; kratší skoky výšky dělá sám detektor
GRAZE_SEMITONES = 0.8
SLIDE_FRAMES = 12  # 120 ms mezi dvěma tóny
GAP_S = 0.15
GAP_BEATS = 0.25
QUIET_DB = 18  # o tolik tišší než předchozí tón = ticho
HARMONICS = (12, 19, 24, 28)  # skoky detektoru na vyšší harmonickou, ne cizí tón

_NAMES = ("c", "cis", "d", "es", "e", "f", "fis", "g", "gis", "a", "b", "h")
_SPELL = {"b-": "b", "e-": "es", "a-": "as", "b": "h", "b#": "his"}


def _octave(o: int) -> str:
    return "¹²³⁴⁵"[o - 4] if 4 <= o <= 8 else ""


def played_name(midi: float) -> str:
    m = int(round(midi))
    return _NAMES[m % 12] + _octave(m // 12 - 1)


def written_name(name: str) -> str:
    """Jméno z music21 („B-4“, „F#5“) česky: b¹, fis²."""
    m = re.fullmatch(r"([A-G])([#-]*)(-?\d)", name)
    if not m:
        return name
    letter, acc, o = m[1].lower(), m[2], int(m[3])
    base = _SPELL.get(letter + acc[:1])
    if base is None:
        base = letter + ("" if not acc else "is" if acc[0] == "#" else "es")
    if len(acc) > 1:
        base += "is" if acc[0] == "#" else "es"
    return base + _octave(o)


def beats_text(b: float) -> str:
    for limit, text in ((0.2, "kousek"), (0.29, "čtvrt doby"), (0.42, "třetinu doby"), (0.63, "půl doby"), (0.88, "tři čtvrtě doby"), (1.25, "celou dobu")):
        if b < limit:
            return text
    return f"{b:.1f} doby".replace(".", ",")


def _sec(s: float) -> str:
    return f"{s:.1f} s".replace(".", ",")


def explain(score, track: PitchTrack, evs, extras, out: dict, applied: float, beat_s: float, th: dict, off: float) -> None:
    """Doplní do výsledku `details` u taktů a `clean` (čistota hry) u celé nahrávky."""
    notes = score.notes
    names = [written_name(sn.name) for sn in notes]
    skip = th.get("skip") or []
    details: dict[int, list[dict]] = {}

    def add(target: dict[int, list[dict]] | list, i: int, kind: str, text: str, severity: str, s: float, e: float, note: bool = True, played: str | None = None) -> None:
        sn = notes[i]
        d = {
            "kind": kind,
            "severity": severity,
            "measure": sn.measure,
            "measure_idx": sn.measure_idx,
            "note_index": sn.note_index if note else None,
            "text": text,
            "played": played,  # jaký tón zazněl (do značky v notách)
            # poslech místa: kousek před a za ním, ať je slyšet souvislost
            "start_ms": max(0, int(round((s + off - 0.6) * 1000))),
            "end_ms": int(round((e + off + 0.5) * 1000)),
        }
        if isinstance(target, list):
            target.append(d)
        else:
            target.setdefault(sn.measure_idx, []).append(d)

    def span(i: int) -> tuple[float, float]:
        ev = evs[i]
        if ev.present and ev.onset_s is not None:
            return ev.onset_s, max(ev.end_f * HOP_S, ev.onset_s + 0.2)
        near = [k for k in range(len(evs)) if evs[k].present and evs[k].onset_s is not None]
        k = min(near, key=lambda x: abs(x - i))
        return evs[k].onset_s, evs[k].onset_s + 0.5

    prev = None
    for i, ev in enumerate(evs):
        if ev.status == "unplayed":
            continue
        s, e = span(i)
        if ev.status == "missing":
            kind, text, played, s, e = _instead(notes, names, track, evs, i, applied, beat_s / (score.beat_q * 60.0 / score.tempo_qpm), s, e)
            add(details, i, kind, text, "error", s, e, played=played)
            continue
        if ev.pitch_status in ("warn", "error") and ev.cents is not None:
            sounded = notes[i].midi + ev.cents / 100.0
            if ev.wrong_note:
                add(details, i, "wrong", f"místo {names[i]} zaznělo {played_name(sounded)}.", ev.pitch_status, s, e, played=played_name(sounded))
            else:
                c = ev.cents
                near = f", skoro {played_name(notes[i].midi + (1 if c > 0 else -1))}" if abs(c) >= 70 else ""
                add(details, i, "high" if c > 0 else "low", f"{names[i]} je {'vysoko' if c > 0 else 'nízko'}, asi o {abs(c):.0f} centů{near}.", ev.pitch_status, s, e)
        if ev.rhythm_status in ("warn", "error") and prev is not None and ev.rhythm_signed:
            b = abs(ev.rhythm_dev_beats)
            gap = _gap_s(track, evs, prev, i)
            rest = notes[i].start_s - (notes[prev].start_s + notes[prev].dur_s) > 0.02
            late = ev.rhythm_signed > 0
            if late and rest:
                why = "pomlka před ní byla moc dlouhá"
            elif late and gap >= GAP_S:
                why = f"mezi {names[prev]} a {names[i]} je mezera {_sec(gap)}"
            elif late:
                why = f"{names[prev]} před ní drželo moc dlouho"
            elif rest:
                why = "pomlka před ní byla moc krátká"
            else:
                why = f"{names[prev]} před ní bylo moc krátké"
            held = notes[prev].dur_s >= 1.49 * score.beat_q * 60.0 / score.tempo_qpm
            if held and not rest and not (late and gap >= GAP_S):
                add(details, i, "late" if late else "early", f"držené {names[prev]} před {names[i]} bylo o {beats_text(b)} {'delší' if late else 'kratší'}.", ev.rhythm_status, evs[prev].onset_s, e)
                prev = i
                continue
            add(details, i, "late" if late else "early", f"{names[i]} přišlo o {beats_text(b)} {'pozdě' if late else 'dřív'}: {why}.", ev.rhythm_status, evs[prev].onset_s, e)
        if ev.present:
            prev = i

    for x in extras:
        a = x["after"]
        between = f"mezi {names[a]} a {names[a + 1]}" if 0 <= a < len(names) - 1 else "na kraji"
        add(details, max(0, a), "extra", f"{between} zaznělo navíc {played_name(x['midi'] - applied / 100.0)}.", "error", x["start_f"] * HOP_S, x["end_f"] * HOP_S, note=False, played=played_name(x["midi"] - applied / 100.0))

    for m in out["measures"]:
        ds = details.get(m["measure_idx"], [])
        if m["tempo_flag"] and m["tempo_bpm"]:
            faster = m["tempo_flag"] == "faster"
            played = out["tempo"]["played_bpm"]
            ds.append({"kind": "tempo", "severity": "warn", "measure": m["measure"], "measure_idx": m["measure_idx"], "note_index": None, "text": f"celý takt je {'rychlejší' if faster else 'pomalejší'} než zbytek (tempo {m['tempo_bpm']:.0f}, jinde {played:.0f}).", "start_ms": m["start_ms"], "end_ms": m["end_ms"]})
        m["details"] = sorted(ds, key=lambda d: (d["note_index"] is None, d["note_index"] or 0))

    clean: list[dict] = []
    if "clean" not in skip:
        _between_notes(notes, names, track, evs, extras, applied, beat_s, lambda *a, **k: add(clean, *a, **k))
        # jiný tón nebo tón navíc už je nahlášený: jeho kousek přes hranici noty není další chyba
        named = [d for ds in details.values() for d in ds if d["kind"] in ("wrong", "extra", "missing")]
        clean = [d for d in clean if d["kind"] != "graze" or not any(abs(d["measure_idx"] - x["measure_idx"]) <= 1 and (x["played"] == d["played"] or x["kind"] == "missing") and d["start_ms"] < x["end_ms"] and x["start_ms"] < d["end_ms"] for x in named)]
        clean.sort(key=lambda d: d["start_ms"])
    out["clean"] = clean


def _instead(notes, names, track: PitchTrack, evs, i: int, applied: float, slow: float, s: float, e: float) -> tuple[str, str, str | None, float, float]:
    """Co znělo v čase, kdy měla zaznít chybějící nota: jiný tón, ticho, nebo na ni nezbylo místo."""
    gone = ("missing", f"{names[i]} chybí, nezaznělo.", None, s, e)
    if not (0 < i < len(notes) - 1 and evs[i - 1].present and evs[i + 1].present) or evs[i - 1].onset_s is None or evs[i + 1].onset_s is None:
        return gone
    t0 = evs[i - 1].onset_s + slow * (notes[i].start_s - notes[i - 1].start_s)
    t1 = min(t0 + slow * notes[i].dur_s, evs[i + 1].onset_s)
    if t1 - t0 < 0.5 * slow * notes[i].dur_s or t1 - t0 < 0.1:
        return ("missing", f"{names[i]} chybí, po {names[i - 1]} přišlo rovnou {names[i + 1]}.", None, s, e)
    a, b = int((t0 + 0.2 * (t1 - t0)) / HOP_S), int((t1 - 0.2 * (t1 - t0)) / HOP_S)
    ok = (track.conf[a:b] >= CONF_THR) & ~np.isnan(track.midi[a:b])
    if ok.mean() < 0.3:
        return ("missing", f"{names[i]} chybí, na jeho místě je ticho.", None, t0, t1)
    m = track.midi[a:b][ok]
    med = float(np.median(m)) - applied / 100.0
    if ok.mean() < 0.6 or np.subtract(*np.percentile(m, [75, 25])) > 0.7 or abs(med - notes[i].midi) < 0.7:
        return gone
    return ("wrong", f"místo {names[i]} zaznělo {'znovu ' if played_name(med) == names[i - 1] else ''}{played_name(med)}.", played_name(med), t0, t1)


def _gap_s(track: PitchTrack, evs, prev: int, i: int) -> float:
    """Jak dlouhé ticho je těsně před nástupem noty i."""
    s = evs[i].start_f
    a = evs[prev].start_f
    tone = track.rms_db[a:s][track.conf[a:s] >= CONF_THR]
    if len(tone) < 3:
        return 0.0
    quiet = track.rms_db < float(np.median(tone)) - QUIET_DB
    k = s
    while k > a and not quiet[k - 1] and s - k < 6:  # nasazení nové noty
        k -= 1
    e = k
    while k > a and quiet[k - 1]:
        k -= 1
    return (e - k) * HOP_S


def _runs(mask: np.ndarray):
    d = np.diff(np.concatenate(([0], mask.astype(int), [0])))
    return zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1))


def _between_notes(notes, names, track: PitchTrack, evs, extras, applied: float, beat_s: float, add) -> None:
    midi = np.nan_to_num(track.midi, nan=-99.0)
    sounded: dict[int, float] = {}
    for i, ev in enumerate(evs):
        if not ev.present or ev.onset_s is None or ev.cents_raw is None:
            continue
        m = notes[i].midi + ev.cents_raw / 100.0
        if ev.wrong_note or abs(ev.cents_raw) > 100:
            # správný tón zněl jen část noty: cizí je pak ten druhý
            m = notes[i].midi + applied / 100.0
            if ev.pitch_status == "error" or np.mean(np.abs(midi[ev.start_f : ev.end_f] - m) < 0.6) < 0.25:
                continue
        sounded[i] = m
    ok = sorted(sounded)
    taken = [(x["start_f"], x["end_f"]) for x in extras]
    for n, i in enumerate(ok):
        cur = sounded[i]
        s = evs[i].start_f
        nxt = next((k for k in range(i + 1, len(evs)) if evs[k].present and evs[k].onset_s is not None), None)
        e = evs[nxt].start_f if nxt is not None else evs[i].end_f
        slide = None
        p = ok[n - 1] if n and ok[n - 1] == i - 1 else None
        if p is not None:
            a, b = max(evs[p].start_f, s - 25), min(e, s + 30)
            lo, hi = sorted((sounded[p], cur))
            if hi - lo >= 1.8:
                inside = (midi[a:b] > lo + 0.6) & (midi[a:b] < hi - 0.6) & (track.conf[a:b] >= CONF_THR)
                for u, v in _runs(inside):
                    seg = midi[a + u : a + v]
                    steps = np.diff(seg) * np.sign(cur - sounded[p])
                    if v - u >= SLIDE_FRAMES and np.ptp(seg) >= 0.5 * (hi - lo - 1.2) and np.mean(steps >= -0.05) >= 0.85:
                        slide = (a + u, a + v)
            rest = notes[i].start_s - (notes[p].start_s + notes[p].dur_s) > 0.02
            gap = _gap_s(track, evs, p, i)
            if slide:
                add(i, "slide", f"přechod {names[p]} → {names[i]} je slyšet jako sjezd ({_sec((slide[1] - slide[0]) * HOP_S)}).", "info", slide[0] * HOP_S, slide[1] * HOP_S)
            elif not rest and gap >= max(GAP_S, GAP_BEATS * beat_s) and evs[i].rhythm_status not in ("warn", "error"):
                add(i, "gap", f"mezi {names[p]} a {names[i]} je mezera {_sec(gap)}, tóny na sebe nenavazují.", "info", s * HOP_S - gap, s * HOP_S)
        # krátce jiný tón uvnitř noty
        seg = midi[s:e]
        d = np.abs(seg - cur)
        off = (track.conf[s:e] >= GRAZE_CONF) & (d >= GRAZE_SEMITONES) & (seg > 0)
        # na krajích noty je sousední tón jen přesah, ne chyba
        edge = max(8, int(0.3 * (e - s)))
        for k, part in ((i - 1, slice(0, edge)), (i + 1, slice(max(0, e - s - edge), None))):
            if 0 <= k < len(notes):
                for x in (sounded.get(k), notes[k].midi + applied / 100.0):
                    if x is not None:
                        off[part] &= np.abs(seg[part] - x) >= 0.6
        for hrm in HARMONICS:
            off &= np.abs(d - hrm) >= 0.5
        for u, v in _runs(off):
            if v - u < GRAZE_FRAMES or np.ptp(seg[u:v]) > 0.8:
                continue
            if any(a < s + v and s + u < b for a, b in taken) or (slide and slide[0] < s + v and s + u < slide[1]):
                continue
            where = "na začátku" if u <= 0.25 * (e - s) else "na konci" if v >= 0.75 * (e - s) else "během"
            name = played_name(float(np.median(seg[u:v])) - applied / 100.0)
            add(i, "graze", f"{where} {names[i]} krátce zaznělo {name}.", "info", (s + u) * HOP_S, (s + v) * HOP_S, played=name)
            break
