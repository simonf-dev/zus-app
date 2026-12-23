"""MusicXML -> sekvence očekávaných not.

Každá nota nese:
  - measure_idx: pořadí taktu v souboru (0-based) – shoduje se s indexem v OSMD MeasureList,
  - measure: číslo taktu, jak je v notách (pro zobrazení),
  - note_index: pořadí noty v taktu (jen noty, bez pomlk a ozdob) – shoduje se s pořadím v OSMD,
  - midi, start/dur v dobách (čtvrťových notách) od začátku skladby.

Ligatury se slučují do jedné noty (housle hrají jeden tón), `tied` obsahuje odkazy
na pokračování, aby se v notách obarvily i ty.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import music21 as m21


@dataclass
class ScoreNote:
    idx: int
    measure_idx: int
    measure: str
    note_index: int
    midi: float
    name: str
    start_q: float  # začátek ve čtvrťových dobách
    dur_q: float
    tied: list[tuple[int, int]] = field(default_factory=list)  # (measure_idx, note_index)
    start_s: float = 0.0
    dur_s: float = 0.0


@dataclass
class Score:
    notes: list[ScoreNote]
    measures: list[dict]  # {measure_idx, measure, start_q, dur_q}
    tempo_qpm: float  # tempo ve čtvrťových dobách za minutu
    beat_q: float  # délka doby (z taktového označení) ve čtvrťových
    title: str

    @property
    def duration_s(self) -> float:
        if not self.measures:
            return 0.0
        last = self.measures[-1]
        return (last["start_q"] + last["dur_q"]) * 60.0 / self.tempo_qpm


def _beat_q(part: m21.stream.Part) -> float:
    ts = part.recurse().getElementsByClass(m21.meter.TimeSignature).first()
    if ts is None:
        return 1.0
    # 6/8 -> doba = tečkovaná čtvrťová; 2/2 -> půlová
    return float(ts.beatDuration.quarterLength)


def load_score(path: str, tempo_bpm: float | None = None) -> Score:
    """Načte MusicXML. tempo_bpm je v dobách taktu (6/8 -> tečkované čtvrťové).

    Když tempo chybí, vezme se z not (MetronomeMark) nebo 80.
    """
    s = m21.converter.parse(path)
    parts = list(s.parts) or [s]
    part = parts[0]  # monofonní housle – první part
    beat_q = _beat_q(part)

    if tempo_bpm is None:
        mm = part.recurse().getElementsByClass(m21.tempo.MetronomeMark).first()
        qpm = float(mm.getQuarterBPM()) if mm is not None and mm.number else 80.0 / beat_q
    else:
        qpm = float(tempo_bpm) * beat_q

    measures_out: list[dict] = []
    notes: list[ScoreNote] = []
    open_tie: ScoreNote | None = None

    for m_idx, meas in enumerate(part.getElementsByClass(m21.stream.Measure)):
        m_start = float(meas.offset)
        m_dur = float(meas.duration.quarterLength) or float(meas.barDuration.quarterLength)
        m_num = str(meas.number) + (meas.numberSuffix or "")
        measures_out.append({"measure_idx": m_idx, "measure": m_num, "start_q": m_start, "dur_q": m_dur})

        # OSMD řadí noty v taktu podle času; při více hlasech bereme jen noty, pořadí podle offsetu
        elems = [
            e
            for e in meas.recurse().notes
            if not e.duration.isGrace
        ]
        elems.sort(key=lambda e: (float(e.getOffsetInHierarchy(meas)), _voice_id(e)))

        n_in_m = 0
        for e in elems:
            if isinstance(e, m21.chord.Chord):
                pitch = max(e.pitches, key=lambda p: p.ps)  # dvojhmaty mimo prototyp – horní tón
                tie = e.tie
            else:
                pitch = e.pitch
                tie = e.tie
            onset_q = m_start + float(e.getOffsetInHierarchy(meas))
            dur_q = float(e.duration.quarterLength)
            tie_type = tie.type if tie is not None else None

            if open_tie is not None and tie_type in ("stop", "continue") and abs(open_tie.midi - pitch.ps) < 0.01:
                open_tie.dur_q += dur_q
                open_tie.tied.append((m_idx, n_in_m))
                if tie_type == "stop":
                    open_tie = None
            else:
                sn = ScoreNote(
                    idx=len(notes),
                    measure_idx=m_idx,
                    measure=m_num,
                    note_index=n_in_m,
                    midi=float(pitch.ps),
                    name=pitch.nameWithOctave,
                    start_q=onset_q,
                    dur_q=dur_q,
                )
                notes.append(sn)
                open_tie = sn if tie_type == "start" else None
            n_in_m += 1

    sec_per_q = 60.0 / qpm
    for n in notes:
        n.start_s = n.start_q * sec_per_q
        n.dur_s = n.dur_q * sec_per_q

    title = ""
    if s.metadata is not None:
        title = s.metadata.title or s.metadata.movementName or ""
    return Score(notes=notes, measures=measures_out, tempo_qpm=qpm, beat_q=beat_q, title=title)


def _voice_id(e) -> int:
    v = e.getContextByClass(m21.stream.Voice)
    try:
        return int(v.id) if v is not None else 0
    except (TypeError, ValueError):
        return 0
