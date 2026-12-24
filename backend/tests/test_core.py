import os
import time

import numpy as np
import pytest

from zus.align import align
from zus.score import load_score

ROOT = os.path.join(os.path.dirname(__file__), "..", "..", "testdata")
SCORES = os.path.join(ROOT, "scores")
RECS = os.path.join(ROOT, "recordings")


def test_score_ties_and_indices():
    s = load_score(os.path.join(SCORES, "valcik_amoll.musicxml"))
    assert len(s.notes) == 29  # 30 notovaných, jedna ligatura
    tied = [n for n in s.notes if n.tied]
    assert len(tied) == 1 and tied[0].tied == [(4, 0)] and tied[0].dur_q == 4.0
    assert s.tempo_qpm == 96
    # note_index v taktu 5 (idx 4): ligovaná E4 je 0, G#4 je 1
    m5 = [n for n in s.notes if n.measure_idx == 4]
    assert [n.note_index for n in m5] == [1, 2]


def _track(segments, hop=0.01):
    """segments: [(midi|None, sekundy)] -> (midi, conf, onset_env)"""
    midi, conf, env = [], [], []
    for m, d in segments:
        k = int(round(d / hop))
        midi += [m if m is not None else np.nan] * k
        conf += [0.9 if m is not None else 0.0] * k
        env += [1.0] + [0.0] * (k - 1)
    return np.array(midi, float), np.array(conf), np.array(env)


def test_align_repeated_notes_and_skip():
    # G4 G4 B4 D5, hraje se G4 G4 (D5 chybí B4) -> B4 vynechaná
    targets = np.array([67.0, 67.0, 71.0, 74.0])
    durs = np.array([0.5, 0.5, 0.5, 0.5])
    midi, conf, env = _track([(None, 0.5), (67, 0.48), (None, 0.02), (67, 0.5), (74, 0.5), (None, 0.5)])
    al = align(midi, conf, targets, env, durs, 0.01)
    assert al.skipped == [False, False, True, False]
    s0, _ = al.note_frames[0]
    s1, _ = al.note_frames[1]
    # hranice smí ležet až LOOKAHEAD rámců před špičkou nástupu (náběh tónu)
    assert 50 - 10 <= s0 <= 50 and 100 - 10 <= s1 <= 101  # opakovaná nota rozdělená na nástupu


def test_align_extra_note():
    targets = np.array([69.0, 72.0])
    durs = np.array([0.5, 0.5])
    midi, conf, env = _track([(None, 0.3), (69, 0.5), (76, 0.25), (72, 0.5), (None, 0.3)])
    al = align(midi, conf, targets, env, durs, 0.01)
    assert al.skipped == [False, False]
    assert any(after == 0 and e - s >= 15 for after, s, e in al.extra_segments)


@pytest.mark.skipif(not os.path.exists(os.path.join(RECS, "06_stupnice_ctvrtton.wav")), reason="spusťte tools/synth.py")
def test_quarter_tone_errors_found_and_clean_take_is_clean():
    from zus.pipeline import analyze

    r = analyze(os.path.join(SCORES, "stupnice_d.musicxml"), os.path.join(RECS, "06_stupnice_ctvrtton.wav"))
    errs = {(n["measure"], n["note_index"]) for n in r["notes"] if n["status"] in ("error", "missing")}
    assert {("2", 2), ("2", 3), ("6", 1)} <= errs
    clean = analyze(os.path.join(SCORES, "stupnice_d.musicxml"), os.path.join(RECS, "01_cista_stupnice.wav"))
    assert clean["summary"]["measures_to_fix"] == 0


@pytest.mark.skipif(not os.path.exists(os.path.join(RECS, "03_cisty_valcik.wav")), reason="spusťte tools/synth.py")
def test_api_flow(tmp_path, monkeypatch):
    monkeypatch.setenv("ZUS_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("ZUS_ADMIN_KEY", raising=False)
    import importlib

    import zus.app as appmod

    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient

    with TestClient(appmod.app) as c:
        with open(os.path.join(SCORES, "valcik_amoll.musicxml"), "rb") as f:
            r = c.post("/api/assignments", data={"title": "Valčík", "preset": "advanced"}, files={"musicxml": ("v.musicxml", f)})
        assert r.status_code == 200, r.text
        a = r.json()
        assert a["beats_per_measure"] == 3 and a["tempo_bpm"] == 96
        st, tt = a["student_token"], a["teacher_token"]
        # žák nevidí učitelský odkaz
        assert "teacher_url" not in c.get(f"/api/student/{st}").json()
        with open(os.path.join(RECS, "03_cisty_valcik.wav"), "rb") as f:
            r = c.post(f"/api/student/{st}/submissions", files={"audio": ("n.wav", f, "audio/wav")})
        sid = r.json()["id"]
        for _ in range(120):
            s = c.get(f"/api/student/{st}/submissions/{sid}").json()
            if s["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert s["status"] == "done", s
        assert s["result"]["summary"]["measures_to_fix"] == 0
        assert c.get(f"/api/teacher/{tt}").json()["submissions"][0]["id"] == sid
        assert c.get(f"/api/teacher/{tt}/submissions/{sid}/audio").status_code == 200
        # přehled jen s klíčem
        assert c.get("/api/admin/overview").status_code == 401
        assert c.get("/api/admin/overview", headers={"X-Admin-Key": "x"}).status_code == 401
        hdr = {"X-Admin-Key": (tmp_path / "admin_key").read_text()}
        o = c.get("/api/admin/overview", headers=hdr).json()
        assert o["stats"] == {"assignments": 1, "submissions": 1, "week": 1, "pending": 0, "failed": 0}
        assert o["assignments"][0]["n_submissions"] == 1
        assert o["recent"][0]["id"] == sid and o["recent"][0]["measures_to_fix"] == 0
        # cizí token nevidí nahrávku
        assert c.get(f"/api/student/xxx/submissions/{sid}").status_code == 404
        assert c.delete(f"/api/teacher/{tt}/submissions/{sid}").json()["ok"]
        assert c.get(f"/api/teacher/{tt}").json()["submissions"] == []
        aid = o["assignments"][0]["id"]
        assert c.delete(f"/api/admin/assignments/{aid}").status_code == 401
        assert c.delete(f"/api/admin/assignments/{aid}", headers=hdr).json()["ok"]
        assert c.get(f"/api/teacher/{tt}").status_code == 404
        assert not (tmp_path / "assignments" / aid).exists()
