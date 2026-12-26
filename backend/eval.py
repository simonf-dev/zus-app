#!/usr/bin/env python
"""Porovná výstup analýzy s ruční anotací a spočítá přesnost a záchyt.

    eval.py [--data ../testdata] [--backend auto] [--preset advanced] [--verbose]

Data:
  <data>/manifest.csv     recording,score,tempo_bpm
  <data>/annotations.csv  recording,measure,note_index,type   (type: intonace|rytmus|vynechana|navic|tempo)
  <data>/scores/<score>.musicxml
  <data>/recordings/<recording>.(wav|webm|m4a|ogg)

Co se počítá jako nahlášená chyba: nota se stavem error / missing a nota navíc
(červená). Oranžová (pozor) a šedá (nejisté) se do přesnosti nepočítají –
oranžová se ukáže zvlášť jako „záchyt včetně pozor“.

Rytmus se anotuje u noty, která trvala jinak (ne u té, která kvůli ní přišla pozdě).

Shoda: nahlášená chyba na stejném taktu a notě jako anotace (u vynechaných a
navíc zahraných not tolerance ±1 nota v taktu). Typ chyby se pro hlavní metriku
neřeší (červená na správném místě je pro učitele správná informace), shoda typu
se vypíše zvlášť. Anotace "tempo" (zrychlení) se hodnotí po taktech; nahlášené
rytmické chyby v taktech se zrychlením se nepočítají jako plané poplachy.
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zus.evaluate import PRESETS  # noqa: E402
from zus.pipeline import analyze  # noqa: E402

TYPE_OF_REPORT = {"missing": "vynechana", "extra": "navic"}


def reported_errors(res: dict) -> list[dict]:
    out = []
    for n in res["notes"]:
        if n["status"] not in ("error", "missing", "extra"):
            continue
        if n["status"] == "missing":
            t = "vynechana"
        elif n["status"] == "extra":
            t = "navic"
        elif n.get("pitch_status") == "error":
            t = "intonace"
        else:
            t = "rytmus"
        out.append({"measure": str(n["measure"]), "note_index": int(n["note_index"]), "type": t, "kind": n["kind"]})
    return out


def warned(res: dict) -> set[tuple[str, int]]:
    return {(str(n["measure"]), int(n["note_index"])) for n in res["notes"] if n["status"] == "warn"}


def match(anns: list[dict], reps: list[dict]):
    """Greedy párování anotace <-> nahlášené chyby."""
    used = set()
    pairs = []
    for a in anns:
        best = None
        for k, r in enumerate(reps):
            if k in used or r["measure"] != a["measure"]:
                continue
            tol = 1 if a["type"] in ("vynechana", "navic") or r["type"] in ("vynechana", "navic") else 0
            d = abs(r["note_index"] - a["note_index"])
            if d <= tol and (best is None or d < best[1] or (d == best[1] and r["type"] == a["type"])):
                best = (k, d)
        if best is not None:
            used.add(best[0])
            pairs.append((a, reps[best[0]]))
        else:
            pairs.append((a, None))
    return pairs, used


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "testdata"))
    p.add_argument("--backend", default="auto", choices=["auto", "crepe", "pyin"])
    p.add_argument("--model", default="tiny", choices=["tiny", "full"])
    p.add_argument("--preset", default="strict", choices=sorted(PRESETS))
    p.add_argument("--only", help="jen nahrávky obsahující tento text")
    p.add_argument("--save", help="uložit výsledky analýz do adresáře (JSON)")
    p.add_argument("--verbose", "-v", action="store_true")
    a = p.parse_args(argv)

    manifest = list(csv.DictReader(open(os.path.join(a.data, "manifest.csv"))))
    anns_by = defaultdict(list)
    for r in csv.DictReader(open(os.path.join(a.data, "annotations.csv"))):
        anns_by[r["recording"]].append(r)

    tot = defaultdict(int)
    per_type = defaultdict(lambda: [0, 0])  # type -> [zachyceno, celkem]
    times = []
    rows = []
    for item in manifest:
        rec = item["recording"]
        if a.only and a.only not in rec:
            continue
        audio = (glob.glob(os.path.join(a.data, "recordings", rec + ".*")) or [None])[0]
        if audio is None:
            print(f"! chybí nahrávka {rec}")
            continue
        xml = os.path.join(a.data, "scores", item["score"] + ".musicxml")
        tempo = float(item["tempo_bpm"]) if item.get("tempo_bpm") else None
        t0 = time.perf_counter()
        try:
            res = analyze(xml, audio, tempo_bpm=tempo, thresholds=PRESETS[a.preset], backend=a.backend, model=a.model)
        except ValueError as e:
            # analýza odmítla nahrávku (ticho apod.) – nic nenahlásila, všechny chyby jsou nezachycené
            n_fn = sum(1 for r in anns_by[rec] if r["type"] != "tempo")
            tot["fn"] += n_fn
            tot["failed"] += 1
            for r in anns_by[rec]:
                if r["type"] != "tempo":
                    per_type[r["type"]][1] += 1
            rows.append((rec, n_fn, 0, 0, n_fn, f"ANALÝZA ODMÍTNUTA: {e}", time.perf_counter() - t0))
            continue
        dt = time.perf_counter() - t0
        times.append((res["audio"]["duration_s"], dt))
        if a.save:
            os.makedirs(a.save, exist_ok=True)
            json.dump(res, open(os.path.join(a.save, rec + ".json"), "w"), ensure_ascii=False, indent=1)

        anns = [{"measure": r["measure"], "note_index": int(r["note_index"]), "type": r["type"]} for r in anns_by[rec] if r["type"] != "tempo"]
        tempo_meas = {r["measure"] for r in anns_by[rec] if r["type"] == "tempo"}
        reps = reported_errors(res)
        pairs, used = match(anns, reps)
        warn = warned(res)

        tp = sum(1 for _, r in pairs if r is not None)
        type_ok = sum(1 for an, r in pairs if r is not None and r["type"] == an["type"])
        fp_list = [r for k, r in enumerate(reps) if k not in used and not (r["measure"] in tempo_meas and r["type"] == "rytmus")]
        neutral = sum(1 for k, r in enumerate(reps) if k not in used and r["measure"] in tempo_meas and r["type"] == "rytmus")
        fn_list = [an for an, r in pairs if r is None]
        warn_hits = sum(1 for an in fn_list if (an["measure"], an["note_index"]) in warn)

        # tempo po taktech
        flagged = {str(m["measure"]) for m in res["measures"] if m.get("tempo_flag")}
        t_tp = len(flagged & tempo_meas)
        t_fp = len(flagged - tempo_meas)

        for an, r in pairs:
            per_type[an["type"]][1] += 1
            per_type[an["type"]][0] += r is not None
        tot["tp"] += tp
        tot["fp"] += len(fp_list)
        tot["fn"] += len(fn_list)
        tot["type_ok"] += type_ok
        tot["warn_hits"] += warn_hits
        tot["neutral"] += neutral
        tot["tempo_tp"] += t_tp
        tot["tempo_fp"] += t_fp
        tot["tempo_all"] += len(tempo_meas)
        rows.append((rec, len(anns), tp, len(fp_list), len(fn_list), res["summary"]["text"], dt))

        if a.verbose:
            print(f"\n== {rec}  ({res['tempo']['text']}, ladění {res['tuning']['offset_cents']:+.0f} c, {dt:.1f} s)")
            for an, r in pairs:
                mark = "OK " if r else "MISS"
                print(f"  {mark} anotace t{an['measure']}/{an['note_index']} {an['type']}" + (f" -> {r['type']}" if r else ""))
            for r in fp_list:
                det = next((n for n in res["notes"] if str(n["measure"]) == r["measure"] and n["note_index"] == r["note_index"] and n["kind"] == r["kind"]), {})
                print(f"  FP   t{r['measure']}/{r['note_index']} {r['type']}  cents={det.get('cents')} dev={det.get('onset_dev_ms')} beats={det.get('rhythm_dev_beats')} conf={det.get('confidence')}")
            if tempo_meas or flagged:
                print(f"  tempo: anotováno {sorted(tempo_meas)}, nahlášeno {sorted(flagged)}")

    print()
    print(f"{'nahrávka':<30} {'anot':>4} {'TP':>3} {'FP':>3} {'FN':>3}  {'čas':>5}  souhrn")
    for rec, na, tp, fp, fn, summ, dt in rows:
        print(f"{rec:<30} {na:>4} {tp:>3} {fp:>3} {fn:>3}  {dt:>4.1f}s  {summ}")
    tp, fp, fn = tot["tp"], tot["fp"], tot["fn"]
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec_ = tp / (tp + fn) if tp + fn else 1.0
    rec_w = (tp + tot["warn_hits"]) / (tp + fn) if tp + fn else 1.0
    print()
    print(f"Přesnost (nahlášené chyby, které jsou skutečné): {prec * 100:5.1f} %   ({tp}/{tp + fp})   cíl ≥ 90 %")
    print(f"Záchyt (skutečné chyby, které jsou nahlášené):   {rec_ * 100:5.1f} %   ({tp}/{tp + fn})   cíl ≥ 70 %")
    print(f"Záchyt včetně oranžové:                          {rec_w * 100:5.1f} %")
    print(f"Shoda typu chyby u zachycených:                  {tot['type_ok']}/{tp}")
    if tot["failed"]:
        print(f"Odmítnuté nahrávky (ticho/šum): {tot['failed']}")
    if tot["neutral"]:
        print(f"Rytmické chyby v taktech se zrychlením (neutrální): {tot['neutral']}")
    if tot["tempo_all"] or tot["tempo_fp"]:
        print(f"Tempo po taktech: zachyceno {tot['tempo_tp']}/{tot['tempo_all']}, plané {tot['tempo_fp']}")
    print("Po typech: " + ", ".join(f"{k} {v[0]}/{v[1]}" for k, v in sorted(per_type.items())))
    if times:
        rate = sum(dt for _, dt in times) / sum(d for d, _ in times)
        print(f"Rychlost: {rate:.3f} s výpočtu na 1 s nahrávky  => 2 min nahrávka ≈ {rate * 120:.1f} s   cíl ≤ 15 s")
    ok = prec >= 0.9 and rec_ >= 0.7
    print("CÍL SPLNĚN" if ok else "CÍL NESPLNĚN")
    return {"precision": prec, "recall": rec_, **tot}


if __name__ == "__main__":
    main()
