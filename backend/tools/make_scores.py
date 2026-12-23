"""Vygeneruje 3 jednoduchá cvičení v MusicXML do testdata/scores.

Jde o vlastní cvičení (autorsky volná) ve stylu začátečnických etud. Pro skutečné
etudy (Wohlfahrt op. 45, Kayser op. 20) použijte MusicXML z IMSLP / MuseScore.
"""

from __future__ import annotations

import os
import sys

import music21 as m21

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..", "testdata", "scores")


def build(title: str, ts: str, key: int, bpm: int, measures: list[list[tuple[str, float]]], tie_pairs=()) -> m21.stream.Score:
    sc = m21.stream.Score()
    sc.insert(0, m21.metadata.Metadata())
    sc.metadata.title = title
    sc.metadata.composer = "cvičení"
    part = m21.stream.Part()
    part.insert(0, m21.instrument.Violin())
    for i, meas in enumerate(measures):
        m = m21.stream.Measure(number=i + 1)
        if i == 0:
            m.insert(0, m21.clef.TrebleClef())
            m.insert(0, m21.key.KeySignature(key))
            m.insert(0, m21.meter.TimeSignature(ts))
            m.insert(0, m21.tempo.MetronomeMark(number=bpm))
        for name, ql in meas:
            if name == "r":
                m.append(m21.note.Rest(quarterLength=ql))
            else:
                m.append(m21.note.Note(name, quarterLength=ql))
        part.append(m)
    for (mi, ni), (mj, nj) in tie_pairs:
        a = list(part.getElementsByClass(m21.stream.Measure)[mi].notes)[ni]
        b = list(part.getElementsByClass(m21.stream.Measure)[mj].notes)[nj]
        a.tie = m21.tie.Tie("start")
        b.tie = m21.tie.Tie("stop")
    sc.append(part)
    return sc


def scale_d() -> m21.stream.Score:
    up = ["D4", "E4", "F#4", "G4", "A4", "B4", "C#5", "D5", "E5", "F#5", "G5", "A5", "B5", "C#6", "D6"]
    seq = up + up[-2::-1]
    seq = seq[:-1]  # 28 not -> 7 taktů po 4 + závěr
    measures = [[(p, 1.0) for p in seq[i : i + 4]] for i in range(0, len(seq), 4)]
    measures.append([("D4", 4.0)])
    return build("Stupnice D dur (2 oktávy)", "4/4", 2, 80, measures)


def etude_detache() -> m21.stream.Score:
    # G dur, osminy, každý tón dvakrát (opakované noty = test nástupů)
    pat = [
        ["G4", "G4", "B4", "B4", "D5", "D5", "B4", "B4"],
        ["A4", "A4", "C5", "C5", "E5", "E5", "C5", "C5"],
        ["B4", "B4", "D5", "D5", "G5", "G5", "D5", "D5"],
        ["C5", "C5", "A4", "A4", "F#4", "F#4", "A4", "A4"],
        ["G4", "B4", "D5", "G5", "F#5", "D5", "A4", "F#4"],
        ["G4", "A4", "B4", "C5", "D5", "E5", "F#5", "G5"],
        ["E5", "C5", "A4", "C5", "D5", "B4", "G4", "B4"],
        ["A4", "F#4", "D4", "F#4", "A4", "D5", "C5", "A4"],
    ]
    measures = [[(p, 0.5) for p in m] for m in pat]
    measures.append([("G4", 2.0), ("G4", 2.0)])
    return build("Etuda détaché G dur", "4/4", 1, 72, measures)


def etude_waltz() -> m21.stream.Score:
    # a moll, 3/4, různé délky, ligatura přes taktovou čáru
    ms = [
        [("A4", 1.0), ("C5", 1.0), ("E5", 1.0)],
        [("D5", 1.5), ("C5", 0.5), ("B4", 1.0)],
        [("C5", 2.0), ("A4", 1.0)],
        [("E4", 3.0)],
        [("E4", 1.0), ("G#4", 1.0), ("B4", 1.0)],
        [("D5", 1.5), ("C5", 0.5), ("B4", 1.0)],
        [("A4", 1.0), ("B4", 0.5), ("C5", 0.5), ("D5", 1.0)],
        [("E5", 2.0), ("E5", 1.0)],
        [("F5", 1.0), ("E5", 1.0), ("D5", 1.0)],
        [("C5", 1.0), ("B4", 1.0), ("A4", 1.0)],
        [("G#4", 2.0), ("B4", 1.0)],
        [("A4", 3.0)],
    ]
    # ligatura: E5 (takt 8, 2. nota) -> nová E5? ne, ligujeme E4 takt 4 -> E4 takt 5 první doba
    return build("Valčík a moll", "3/4", 0, 96, ms, tie_pairs=[((3, 0), (4, 0))])


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, fn in [("stupnice_d", scale_d), ("etuda_detache", etude_detache), ("valcik_amoll", etude_waltz)]:
        path = os.path.join(OUT, f"{name}.musicxml")
        fn().write("musicxml", fp=path)
        print(path)


if __name__ == "__main__":
    main()
