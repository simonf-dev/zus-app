#!/usr/bin/env python
"""CLI: analyze.py noty.musicxml nahravka.wav [--tempo 80] [--html out.html] [--json out.json]

Vypíše tabulku not a volitelně vygeneruje HTML s obarvenými notami.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zus.evaluate import PRESETS  # noqa: E402
from zus.pipeline import analyze  # noqa: E402

COLORS = {"ok": "\033[32m", "warn": "\033[33m", "error": "\033[31m", "missing": "\033[31m", "extra": "\033[35m", "uncertain": "\033[90m"}
RESET = "\033[0m"


def print_table(res: dict, color: bool) -> None:
    def c(st, s):
        return f"{COLORS.get(st, '')}{s}{RESET}" if color else s

    print(f"{'takt':>4} {'#':>2} {'nota':<5} {'centy':>6} {'nástup':>8} {'odch.':>6} {'výška':<9} {'rytmus':<9} {'jistota':>7}  stav")
    for n in res["notes"]:
        if n["kind"] == "extra":
            line = f"{n['measure']:>4} {n['note_index']:>2} {'+' + n['played_pitch']:<5} {'':>6} {n['onset_ms']:>7}ms {'':>6} {'':<9} {'':<9} {n['confidence']:>7.2f}  NAVÍC"
            print(c("extra", line))
            continue
        cents = "" if n["cents"] is None else f"{n['cents']:+.0f}"
        onset = "" if n["onset_ms"] is None else f"{n['onset_ms']}ms"
        dev = "" if n["onset_dev_ms"] is None else f"{n['onset_dev_ms']:+d}"
        line = f"{n['measure']:>4} {n['note_index']:>2} {n['expected_pitch']:<5} {cents:>6} {onset:>8} {dev:>6} {n['pitch_status']:<9} {n['rhythm_status']:<9} {n['confidence']:>7.2f}  {n['status']}"
        print(c(n["status"], line))
    print()
    for m in res["measures"]:
        tempo = f" tempo {m['tempo_bpm']:.0f}" if m.get("tempo_bpm") else ""
        print(c(m["status"], f"takt {m['measure']:>3}: {m['status']:<9} {', '.join(m['issues'])}{tempo}"))
    print()
    print("Souhrn:", res["summary"]["text"])
    if res["tempo"]["text"]:
        print("Tempo:", res["tempo"]["text"])
    print(f"Ladění nástroje: {res['tuning']['offset_cents']:+.0f} c (odečteno {res['tuning']['applied_cents']:+.0f} c)")
    print("Čas analýzy:", ", ".join(f"{k} {v:.2f}s" for k, v in res["timings_s"].items()), f"[{res['pitch_backend']}]")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("musicxml")
    p.add_argument("audio")
    p.add_argument("--tempo", type=float, help="tempo v dobách za minutu (výchozí z not)")
    p.add_argument("--preset", choices=sorted(PRESETS), default="advanced")
    p.add_argument("--backend", choices=["auto", "crepe", "pyin"], default="auto")
    p.add_argument("--model", choices=["tiny", "full"], default="tiny", help="model CREPE")
    p.add_argument("--json", help="uložit výsledek jako JSON")
    p.add_argument("--html", help="vygenerovat HTML s obarvenými notami")
    p.add_argument("--quiet", action="store_true")
    a = p.parse_args(argv)

    res = analyze(a.musicxml, a.audio, tempo_bpm=a.tempo, thresholds=PRESETS[a.preset], backend=a.backend, model=a.model)
    if not a.quiet:
        print_table(res, sys.stdout.isatty())
    if a.json:
        with open(a.json, "w") as f:
            json.dump(res, f, ensure_ascii=False, indent=1)
    if a.html:
        from zus.report import write_report

        write_report(a.html, a.musicxml, a.audio, res)
        if not a.quiet:
            print("HTML:", a.html)
    return res


if __name__ == "__main__":
    main()
