import os
import time

import numpy as np
import pytest

from zus.align import align
from zus.evaluate import PRESETS
from zus.pipeline import analyze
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
    import importlib

    import zus.app as appmod

    appmod = importlib.reload(appmod)
    from fastapi.testclient import TestClient

    with TestClient(appmod.app) as c:
        def login(username, password):
            return c.post("/api/login", data={"username": username, "password": password})

        def create_piece():
            with open(os.path.join(SCORES, "valcik_amoll.musicxml"), "rb") as f:
                return c.post("/api/pieces", data={"title": "Valčík"}, files={"musicxml": ("v.musicxml", f)})

        def assign(student, **data):
            return c.post(f"/api/admin/students/{student}/assignments", data=data)

        # bez přihlášení nic
        assert create_piece().status_code == 401
        for method, url in [("GET", "/overview"), ("POST", "/students"), ("GET", "/students/x"), ("DELETE", "/students/x"), ("POST", "/students/x/assignments"), ("POST", "/demo")]:
            assert c.request(method, "/api/admin" + url).status_code == 401, url
        assert login("admin", "spatne").status_code == 401 and login("nikdo", "zus").status_code == 401
        # výchozí žák: vlastní stránka ano, správa ne
        assert login("Žák", "zus").json()["role"] == "student"
        assert c.get("/api/home").json()["name"] == "Matěj (ukázka)"
        assert c.get("/api/admin/overview").status_code == 403 and create_piece().status_code == 403
        c.post("/api/logout")
        assert c.get("/api/me").status_code == 401
        assert login("admin", "zus").json() == {"username": "admin", "role": "teacher", "name": None, "default_password": True}

        eva, jan = (c.post("/api/admin/students", data={"name": n}).json() for n in ("Eva", "Jan"))
        eva_login, jan_login = eva["login"], jan["login"]
        eva, jan = eva["id"], jan["id"]
        assert c.post("/api/admin/students", data={"name": " Eva "}).status_code == 400
        # knihovna skladeb: obecná a moje
        lib = c.get("/api/pieces").json()
        assert lib["mine"] == [] and lib["library"]
        for p in lib["library"]:
            tt = assign(jan, piece=p["id"]).json()["teacher_token"]
            assert c.get(f"/api/teacher/{tt}").json()["tempo_bpm"] == p["tempo_bpm"]
            assert c.delete(f"/api/teacher/{tt}").json()["ok"]
        assert c.post("/api/pieces", data={"title": "x"}, files={"musicxml": ("x.xml", b"x" * 50)}).status_code == 400
        pid = create_piece().json()["id"]
        assert c.get(f"/api/pieces/{pid}/score").status_code == 200
        assert c.delete(f"/api/pieces/{lib['library'][0]['id']}").status_code == 400
        # PDF: stránky jako obrázky, nahrávka se jen uloží k poslechu
        from PIL import Image

        Image.new("RGB", (600, 800), "white").save(tmp_path / "n.pdf", save_all=True, append_images=[Image.new("RGB", (600, 800), "white")])
        up = lambda data: c.post("/api/pieces", data={"title": "PDF"}, files={"musicxml": ("n.pdf", data)})  # noqa: E731
        assert up(b"%PDF-1.4 broken").status_code == 400
        pdf = up((tmp_path / "n.pdf").read_bytes()).json()["id"]
        assert c.get(f"/api/pieces/{pdf}").json()["pages"] == 2 and c.get(f"/api/pieces/{pdf}/pages/2").headers["content-type"] == "image/png"
        assert c.get(f"/api/pieces/{pdf}/pages/3").status_code == 404
        pt = assign(jan, piece=pdf, goal=2).json()["teacher_token"]
        ps = appmod.db.assigned("student_id", jan)[0]["token"]
        assert c.get(f"/api/teacher/{pt}").json()["pages"] == 2 and c.get(f"/api/student/{ps}/pages/1").status_code == 200
        with open(os.path.join(RECS, "03_cisty_valcik.wav"), "rb") as f:
            sid = c.post(f"/api/student/{ps}/submissions", files={"audio": ("n.wav", f, "audio/wav")}).json()["id"]
        for _ in range(240):
            s = c.get(f"/api/student/{ps}/submissions/{sid}").json()
            if s["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert s["result"]["audio_only"] and s["duration_s"] > 20 and c.get(f"/api/student/{ps}/submissions/{sid}/audio").status_code == 200, s
        t = c.get(f"/api/teacher/{pt}").json()
        assert t["played"] == 1 and t["submissions"][0]["audio_only"] == 1
        assert c.post(f"/api/teacher/{pt}/settings", data={"preset": "strict", "goal": 3}).json() == {"requeued": 0}
        c.delete(f"/api/teacher/{pt}")
        c.delete(f"/api/pieces/{pdf}")
        # stejná skladba, každý žák svoje nastavení
        assert assign(eva, piece="../x").status_code == 404 and assign(eva, piece=pid, tempo_bpm=1).status_code == 400
        tt = assign(eva, piece=pid, preset="advanced", goal=5, note=" Pomalu. ").json()["teacher_token"]
        jan_tt = assign(jan, piece=pid, preset="beginner", tempo_bpm=70).json()["teacher_token"]
        a, b = (c.get(f"/api/teacher/{t}").json() for t in (tt, jan_tt))
        assert (a["student"]["name"], a["title"], a["preset"], a["tempo_bpm"], a["beats_per_measure"]) == ("Eva", "Valčík", "advanced", 96, 3)
        assert (b["student"]["name"], b["preset"], b["tempo_bpm"], b["goal"]) == ("Jan", "beginner", 70, None)

        def as_user(creds):
            assert login(creds["username"], creds["password"]).status_code == 200

        def as_teacher():
            as_user({"username": "admin", "password": "zus"})

        # ukázka od učitele
        assert c.post(f"/api/pieces/{pid}/sample", files={"audio": ("x.wav", b"x" * 2000)}).status_code == 400
        with open(os.path.join(RECS, "03_cisty_valcik.wav"), "rb") as f:
            assert c.post(f"/api/pieces/{pid}/sample", files={"audio": ("u.wav", f)}).status_code == 200

        as_user(jan_login)
        other = c.get("/api/home").json()["assignments"][0]["token"]
        as_user(eva_login)
        [task] = c.get("/api/home").json()["assignments"]
        st = task["token"]
        assert (task["goal"], task["played"], task["new_comments"]) == (5, 0, 0)
        pub = c.get(f"/api/student/{st}").json()
        assert "teacher_token" not in pub and pub["student"]["name"] == "Eva"
        assert pub["note"] == "Pomalu." and pub["has_sample"]
        assert c.get(f"/api/student/{st}/sample").headers["content-type"] == "audio/mp4"
        assert c.get(f"/api/teacher/{tt}").status_code == 403 and c.get(f"/api/teacher/{tt}/score").status_code == 404
        assert c.get(f"/api/student/{other}").status_code == 404  # cizí zadání
        with open(os.path.join(RECS, "03_cisty_valcik.wav"), "rb") as f:
            sid = c.post(f"/api/student/{st}/submissions", files={"audio": ("n.wav", f, "audio/wav")}).json()["id"]
        for _ in range(120):
            s = c.get(f"/api/student/{st}/submissions/{sid}").json()
            if s["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        assert s["status"] == "done", s
        assert s["result"]["summary"]["measures_to_fix"] == 0
        assert [x["id"] for x in c.get(f"/api/student/{st}").json()["submissions"]] == [sid]
        assert "audio_path" not in c.get(f"/api/student/{st}").json()["submissions"][0]
        assert c.get("/api/home").json()["assignments"][0]["played"] == 1
        assert c.post(f"/api/student/{st}/submissions/{sid}/star", data={"on": "true"}).status_code == 200
        # žákův filtr: vidí jen vybrané kontroly, uložený výsledek pro učitele zůstává
        full = ["notes", "pitch", "rhythm", "tempo", "clean"]
        view = lambda *on: c.get(f"/api/student/{st}/submissions/{sid}/view", params={"checks": list(on)})  # noqa: E731
        assert c.get(f"/api/student/{st}").json()["checks"] == full
        assert view("x").status_code == 400
        t0 = time.time()
        assert view("notes", "pitch").json()["result"]["checks"] == ["notes", "pitch"] and time.time() - t0 < 10
        assert view(*full).json()["result"]["checks"] == full
        assert c.get(f"/api/student/{st}/submissions/{sid}").json()["result"]["checks"] == full
        c.post(f"/api/student/{st}/checks", data={"checks": ["notes"]})
        assert c.get(f"/api/student/{st}").json()["checks"] == ["notes"]
        c.post(f"/api/student/{st}/checks")
        assert c.get(f"/api/student/{st}").json()["checks"] == full
        assert c.post(f"/api/teacher/{tt}/submissions/{sid}/comment", data={"text": "x"}).status_code == 403
        # druhý žák se k nahrávce nedostane
        as_user(jan_login)
        assert c.get(f"/api/student/{st}/submissions/{sid}").status_code == 404
        assert c.post(f"/api/student/{other}/submissions/{sid}/star", data={"on": "true"}).status_code == 404
        assert c.get(f"/api/student/{other}").json()["submissions"] == []
        assert c.get(f"/api/student/{other}/submissions/{sid}").status_code == 404
        assert c.get(f"/api/student/{other}/submissions/{sid}/audio").status_code == 404
        assert c.get(f"/api/student/xxx/submissions/{sid}").status_code == 404
        as_teacher()
        assert c.get(f"/api/teacher/{tt}").json()["submissions"][0]["student_name"] == "Eva"
        # vybraná a viděná nahrávka; komentář pak žák vidí jako nový
        [rec] = c.get("/api/admin/overview").json()["recent"]
        assert (rec["id"], rec["starred"], rec["teacher_seen"]) == (sid, 1, 0)
        c.post(f"/api/teacher/{tt}/submissions/{sid}/viewed", data={"on": "true"})
        assert c.get("/api/admin/overview").json()["recent"][0]["teacher_seen"] == 1
        c.post(f"/api/teacher/{tt}/submissions/{sid}/comment", data={"text": "Pěkné!"})
        as_user(eva_login)
        assert c.get("/api/home").json()["assignments"][0]["new_comments"] == 1
        mine = c.get(f"/api/student/{st}").json()["submissions"][0]
        assert (mine["comment"], mine["starred"]) == ("Pěkné!", 1)
        c.post(f"/api/student/{st}/submissions/{sid}/seen")
        assert c.get("/api/home").json()["assignments"][0]["new_comments"] == 0
        # nové heslo od učitele odhlásí žáka a staré přestane platit
        eva_cookie = c.cookies["zus_session"]
        as_teacher()
        new = c.post(f"/api/admin/students/{eva}/login").json()
        assert new["username"] == eva_login["username"] == "eva"
        assert login(**eva_login).status_code == 401 and login(**new).status_code == 200
        assert appmod.db.session_account(appmod.auth.token_hash(eva_cookie)) is None
        as_teacher()
        assert c.get(f"/api/teacher/{tt}/submissions/{sid}/audio").status_code == 200

        o = c.get("/api/admin/overview").json()
        assert [(g["goal"], g["played"]) for g in o["students"][0]["goals"]] == [(5, 1)]
        assert o["recent"][0]["student_name"] == "Eva" and o["recent"][0]["measures_to_fix"] == 0
        assert [(x["name"], x["n_submissions"]) for x in o["students"]] == [("Eva", 1), ("Jan", 0), ("Matěj (ukázka)", 0)]
        assert o["students"][0]["total_s"] > 20

        # změna přísnosti přehodnotí nahrávky
        assert c.post(f"/api/teacher/{tt}/settings", data={"preset": "x"}).status_code == 400
        assert c.post(f"/api/teacher/{tt}/settings", data={"preset": "strict", "skip": ["notes", "pitch", "rhythm", "tempo", "clean"]}).status_code == 400
        assert c.post(f"/api/teacher/{tt}/settings", data={"preset": "beginner", "skip": ["rhythm"]}).json() == {"requeued": 1}
        assert c.post(f"/api/teacher/{tt}/settings", data={"preset": "beginner", "skip": ["rhythm"], "note": "Jen vzkaz"}).json() == {"requeued": 0}
        # intonace přísně, zbytek mírně
        assert c.post(f"/api/teacher/{jan_tt}/settings", data={"preset": "beginner", "level_pitch": "strict", "level_rhythm": "beginner"}).json() == {"requeued": 0}
        th = c.get(f"/api/teacher/{jan_tt}").json()["thresholds"]
        assert (th["cents_ok"], th["rhythm_ok_beat"], th["levels"]) == (15, 0.25, {"pitch": "strict"})
        assert c.post(f"/api/teacher/{jan_tt}/settings", data={"preset": "beginner", "level_pitch": "x"}).status_code == 400
        assert c.get(f"/api/teacher/{jan_tt}").json()["thresholds"]["skip"] == []  # Jana se to netýká
        for _ in range(120):
            s = c.get(f"/api/teacher/{tt}/submissions/{sid}").json()
            if s["status"] in ("done", "failed"):
                break
            time.sleep(0.5)
        th = s["result"]["thresholds"]
        assert (th["cents_ok"], th["skip"]) == (30, ["rhythm"])
        assert {n["rhythm_status"] for n in s["result"]["notes"]} == {"na"}

        # hodina: úkol platí dál s novým cílem, počítá se od nuly; pak končí
        time.sleep(1.1)
        got = {b["key"]: b for b in d["badges"]["items"]} if (d := c.get(f"/api/admin/students/{eva}").json()) else {}
        assert (got["plays"]["value"], got["streak"]["value"], got["clean"]["level"], d["badges"]["streak"]) == (1, 1, 1, 1)
        body = {"note": "Pěkně", "private_note": "tajné", "next_date": "2027-01-08", "tasks": [{"token": tt, "keep": True, "goal": 7, "note": "Zpaměti"}, {"token": jan_tt, "keep": False}]}
        assert c.post(f"/api/admin/students/{eva}/lessons", json=body).json()["ok"]
        d = c.get(f"/api/admin/students/{eva}").json()
        [les] = d["lessons"]
        assert (les["note"], les["next_date"], [(x["played"], x["goal"], x["next_goal"]) for x in les["review"]]) == ("Pěkně", "2027-01-08", [(1, None, 7)])
        assert [(x["played"], x["goal"], x["note"]) for x in d["assignments"]] == [(0, 7, "Zpaměti")]
        assert c.get(f"/api/teacher/{jan_tt}").json()["ended_at"] is None  # cizí úkol se zápisem nezmění
        assert c.get(f"/api/teacher/{tt}").json()["history"][0]["played"] == 1
        as_user(new)
        assert "tajné" not in c.get("/api/home").text and c.get("/api/home").json()["lesson"]["note"] == "Pěkně"
        assert c.post(f"/api/admin/students/{eva}/lessons", json=body).status_code == 403
        as_teacher()
        assert c.post(f"/api/admin/lessons/{les['id']}", json={"note": "Oprava"}).json()["ok"]
        c.post(f"/api/admin/students/{eva}/lessons", json={"tasks": [{"token": tt, "keep": False}]})
        o2 = c.get("/api/admin/overview").json()["students"][0]
        assert o2["goals"] == [] and c.get(f"/api/teacher/{tt}").json()["ended_at"]
        c.post(f"/api/teacher/{tt}/ended", data={"on": "false"})
        assert c.get(f"/api/teacher/{tt}").json()["ended_at"] is None

        # smazání žáka smaže i jeho nahrávky a soubory
        aid = o["recent"][0]["assignment_id"]
        sdir = tmp_path / "assignments" / aid / "submissions"
        assert any(sdir.iterdir())
        assert c.delete(f"/api/admin/students/{eva}").json()["ok"]
        assert c.get(f"/api/student/{st}").status_code == 404
        assert c.get(f"/api/teacher/{tt}").status_code == 404
        assert not (tmp_path / "assignments" / aid).exists()
        # po smazání skladby zadaný úkol zůstane, jen bez ukázky
        assert c.get(f"/api/teacher/{jan_tt}").json()["has_sample"]
        assert c.delete(f"/api/pieces/{pid}").json()["ok"]
        assert c.get(f"/api/teacher/{jan_tt}").json()["has_sample"] is False
        assert c.get(f"/api/teacher/{jan_tt}/score").status_code == 200

        # ukázka: čistá nahrávka bez chyb, ostatní s chybou
        assert c.post("/api/admin/demo").json()["ok"]
        for _ in range(240):
            o = c.get("/api/admin/overview").json()
            if all(r["status"] in ("done", "failed") for r in o["recent"]):
                break
            time.sleep(0.5)
        assert [r["status"] for r in o["recent"]] == ["done"] * 4, o["recent"]
        assert sorted(bool(r["measures_to_fix"]) for r in o["recent"]) == [False, True, True, True], o["recent"]
        assert len(o["students"]) == 2  # ukázka patří výchozímu Matějovi

        # změna hesla a brzda proti hádání
        assert c.post("/api/me/password", data={"old": "x", "new": "dlouheheslo"}).status_code == 400
        assert c.post("/api/me/password", data={"old": "zus", "new": "abc"}).status_code == 400
        assert c.post("/api/me/password", data={"old": "zus", "new": "dlouheheslo"}).status_code == 200
        assert c.get("/api/me").json()["default_password"] is False
        assert login("admin", "zus").status_code == 401
        assert [login("admin", "x").status_code for _ in range(10)][-1] == 429
        assert login("admin", "dlouheheslo").status_code == 429


def test_old_db_migration(tmp_path):
    """Databáze z verze bez žáků se doplní a staré nahrávky zůstanou."""
    import sqlite3

    from zus.db import DB

    p = str(tmp_path / "zus.sqlite")
    c = sqlite3.connect(p)
    c.executescript("""
        CREATE TABLE assignment (id TEXT PRIMARY KEY, title TEXT NOT NULL, musicxml_path TEXT NOT NULL, tempo_bpm REAL NOT NULL, beats_per_measure REAL,
            preset TEXT NOT NULL, thresholds TEXT NOT NULL, student_token TEXT NOT NULL UNIQUE, teacher_token TEXT NOT NULL UNIQUE, n_notes INTEGER, created_at TEXT NOT NULL);
        CREATE TABLE submission (id TEXT PRIMARY KEY, assignment_id TEXT NOT NULL REFERENCES assignment(id) ON DELETE CASCADE, audio_path TEXT NOT NULL,
            created_at TEXT NOT NULL, status TEXT NOT NULL, error TEXT, result TEXT, summary TEXT, duration_s REAL);
        INSERT INTO assignment VALUES ('a','T','x',80,4,'beginner','{}','s','t',1,'2026-01-01');
        INSERT INTO submission (id, assignment_id, audio_path, created_at, status) VALUES ('n','a','y','2026-01-01','failed');
    """)
    c.commit()
    c.close()
    DB(p)
    db = DB(p)  # druhé spuštění nesmí spadnout
    assert db.submission_list()[0]["student_name"] is None
    db.create_student("e", "Eva", "tok")
    db.assign("a", "e", "pair")
    assert db.assigned("token", "pair")[0]["student_name"] == "Eva"


def test_shared_assignments_are_split(tmp_path, monkeypatch):
    """Úkol zadaný dvěma žákům se rozdělí na dva, nahrávky zůstanou u svého žáka a vlastní noty se objeví ve skladbách."""
    import importlib
    import shutil

    from zus.db import DB

    adir = tmp_path / "assignments" / "a"
    (adir / "submissions").mkdir(parents=True)
    shutil.copy(os.path.join(SCORES, "valcik_amoll.musicxml"), adir / "score.musicxml")
    with open(adir / "score.musicxml", "a") as f:
        f.write("<!-- vlastní -->")
    db = DB(str(tmp_path / "zus.sqlite"))
    db.create_assignment(id="a", title="Moje", musicxml_path=str(adir / "score.musicxml"), tempo_bpm=96, beats_per_measure=3, preset="beginner", thresholds={"skip": []}, student_token="s", teacher_token="t", n_notes=1)
    for n in ("Eva", "Jan"):
        db.create_student(n, n, "tok" + n)
        db.assign("a", n, "pair" + n)
        (adir / "submissions" / f"{n}.wav").write_text(n)
        db.create_submission(n, "a", str(adir / "submissions" / f"{n}.wav"), n)
        db.set_status(n, "failed")
    db.update_assignment("a", preset="relaxed", thresholds={"cents_ok": 40, "skip": ["tempo"]})
    monkeypatch.setenv("ZUS_DATA_DIR", str(tmp_path))
    import zus.app as appmod

    for _ in range(2):  # druhý start už nic nemění
        importlib.reload(appmod)
        d = appmod.db
        tasks = {n: d.assigned("student_id", n) for n in ("Eva", "Jan")}
        assert [len(v) for v in tasks.values()] == [1, 1]
        assert tasks["Eva"][0]["assignment_id"] != tasks["Jan"][0]["assignment_id"] and tasks["Jan"][0]["token"] == "pairJan"
        for n, [t] in tasks.items():
            [sub] = d.submissions(t["assignment_id"])
            assert sub["student_id"] == n and t["assignment_id"] in sub["audio_path"] and open(sub["audio_path"]).read() == n
            assert os.path.exists(d.assignment_by("id", t["assignment_id"])["musicxml_path"])
        assert [p["title"] for p in d.pieces()] == ["Moje"]
        # zrušená úroveň Volná přešla na Začátečníka
        assert all((a["preset"], a["thresholds"]["cents_ok"], a["thresholds"]["skip"]) == ("beginner", 30, ["tempo"]) for a in d.assignments())
    assert not (adir / "submissions" / "Jan.wav").exists()


@pytest.mark.parametrize("cents", [-27, -45, 35])
def test_detuned_violin_is_not_out_of_tune(tmp_path, cents):
    """Celý nástroj naladěný jinak není falešná hra (dřív se nad 25 c neodečetlo nic)."""
    import librosa
    import soundfile as sf

    y, sr = librosa.load(os.path.join(RECS, "03_cisty_valcik.wav"), sr=16000)
    p = str(tmp_path / "a.wav")
    sf.write(p, librosa.resample(y, orig_sr=16000, target_sr=16000 * 2 ** (-cents / 1200)), sr)
    r = analyze(os.path.join(SCORES, "valcik_amoll.musicxml"), p, thresholds=PRESETS["beginner"])
    assert abs(r["tuning"]["applied_cents"] - cents) < 6
    assert r["summary"]["measures_to_fix"] == 0 and r["summary"]["measures_warn"] == 0, r["summary"]


def _play(sc, path, cents, noise_start=False, hold=1.0):
    """Jednoduché „housle“: cents = odchylka podle výšky tónu, hold = jak dlouho drží dlouhé noty."""
    import soundfile as sf

    sr, rng = 16000, np.random.default_rng(1)
    y = [rng.normal(size=int(1.5 * sr)) * 0.001]
    if noise_start:
        k = int(0.3 * sr)
        y[0][2000 : 2000 + k] += rng.normal(size=k) * 0.05 * np.exp(-np.arange(k) / 1500)
    for n in sc.notes:
        dur = n.dur_s * (hold if n.dur_s >= 1.0 else 1.0)
        t = np.arange(int(dur * sr)) / sr
        f = 440 * 2 ** ((n.midi - 69 + cents.get(n.midi, 0) / 100) / 12)
        x = sum(np.sin(2 * np.pi * f * k * t + k) / k for k in range(1, 9))
        y.append(0.13 * x * np.minimum(1, np.minimum((t + 0.004) / 0.04, (t[-1] - t + 0.01) / 0.04)))
    y.append(rng.normal(size=sr) * 0.001)
    sf.write(path, np.concatenate(y).astype(np.float32), sr)


def test_real_violin_habits(tmp_path):
    """Z první skutečné nahrávky: rozladěné prázdné struny, C soustavně o čtvrttón níž, rána na začátku."""
    xml, p = os.path.join(SCORES, "valcik_amoll.musicxml"), str(tmp_path / "a.wav")
    sc = load_score(xml)
    _play(sc, p, {69.0: -15, 76.0: 35, 72.0: -52}, noise_start=True)
    r = analyze(xml, p, thresholds=PRESETS["beginner"])
    notes = [n for n in r["notes"] if n["kind"] == "note"]
    assert not r["mismatch"] and len(notes) == len(r["notes"])
    for n, sn in zip(notes, sc.notes):  # nic není posunuté ani zaměněné za sousední tón
        assert n["onset_ms"] is not None and abs(n["onset_ms"] - 1500 - sn.start_s * 1000) < 130, n
    assert {n["pitch_status"] for n in notes if n["expected_midi"] in (69, 76)} == {"ok"}
    assert any("Struna E" in t for t in r["summary"]["tips"]), r["summary"]
    assert any("c²" in t for t in r["summary"]["tips"]), r["summary"]


def test_short_held_notes_are_not_errors(tmp_path):
    xml, p = os.path.join(SCORES, "valcik_amoll.musicxml"), str(tmp_path / "a.wav")
    _play(load_score(xml), p, {}, hold=0.65)
    r = analyze(xml, p, thresholds=PRESETS["beginner"])
    held = [n for a, n in zip(r["notes"], r["notes"][1:]) if n["rhythm_status"] == "error"]
    assert not held, held


def _play_events(path, events, sr=16000):
    """Housle z úseků (začátek, konec, midi na začátku, midi na konci)."""
    import soundfile as sf

    rng = np.random.default_rng(1)
    y = rng.normal(size=int((max(e[1] for e in events) + 0.6) * sr)) * 0.001
    for a, b, m0, m1 in events:
        n = int((b - a) * sr)
        t = np.arange(n) / sr
        f = 440 * 2 ** ((np.linspace(m0, m1, n) - 69) / 12)
        ph = 2 * np.pi * np.cumsum(f) / sr
        x = sum(np.sin(k * ph + k) / k**1.1 for k in range(1, 9))
        env = np.minimum(1, np.minimum((t + 0.004) / 0.03, (t[-1] - t + 0.006) / 0.03))
        i = int(a * sr)
        y[i : i + n] += 0.13 * x * env
    sf.write(path, y.astype(np.float32), sr)


def test_mistakes_are_named(tmp_path):
    """Špatný tón, zavadění, sjezd, mezera a krátká nota se popíšou konkrétně."""
    from zus.explain import written_name

    assert [written_name(x) for x in ("B-4", "B4", "F#5", "E-3", "G3", "C5")] == ["b¹", "h¹", "fis²", "es", "g", "c²"]
    xml = os.path.join(SCORES, "valcik_amoll.musicxml")
    sc = load_score(xml, 80)
    base = [[0.3 + n.start_s, 0.3 + n.start_s + n.dur_s, n.midi, n.midi] for n in sc.notes]

    def run(change):
        ev = [list(x) for x in base]
        ev = change(ev) or ev
        _play_events(str(tmp_path / "a.wav"), ev)
        r = analyze(xml, str(tmp_path / "a.wav"), tempo_bpm=80, thresholds=PRESETS["beginner"])
        return [(d["kind"], d["measure_idx"], d["note_index"], d["text"]) for m in r["measures"] for d in m["details"]], [(d["kind"], d["measure_idx"], d["note_index"], d["text"]) for d in r["clean"]]

    assert run(lambda ev: None) == ([], [])
    k = 7
    n = sc.notes[k]
    where = (n.measure_idx, n.note_index)

    def wrong(ev):
        ev[k][2] = ev[k][3] = n.midi + 3

    errs, _ = run(wrong)
    assert [(d[0], d[1:3]) for d in errs] == [("wrong", where)] and errs[0][3] == "místo a¹ zaznělo znovu c².", errs

    def graze(ev):
        a, b, m, _ = ev[k]
        mid = (a + b) / 2
        return ev[:k] + [[a, mid - 0.06, m, m], [mid - 0.06, mid + 0.06, m + 5, m + 5], [mid + 0.06, b, m, m]] + ev[k + 1 :]

    errs, clean = run(graze)
    assert errs == [] and [(d[0], d[1:3]) for d in clean] == [("graze", where)], (errs, clean)

    j = next(i for i in range(3, len(base)) if abs(sc.notes[i].midi - sc.notes[i - 1].midi) >= 3)

    def slide(ev):
        a, _, m, _ = ev[j]
        ev[j - 1][1] = a - 0.12
        ev[j][0] = a + 0.12
        return ev[:j] + [[a - 0.12, a + 0.12, ev[j - 1][2], m]] + ev[j:]

    _, clean = run(slide)
    assert [d[0] for d in clean] == ["slide"] and clean[0][1:3] == (sc.notes[j].measure_idx, sc.notes[j].note_index), clean

    def gap(ev):
        ev[k][1] -= 0.3

    errs, clean = run(gap)
    assert errs == [] and [d[0] for d in clean] == ["gap"] and clean[0][2] == sc.notes[k + 1].note_index, (errs, clean)


def test_badges():
    from datetime import date

    from zus import badges

    def play(day, title="A", fix=0, played=10, hour="20:00:00"):
        return {"created_at": f"2026-12-{day:02d}T{hour}+00:00", "title": title, "measures_to_fix": fix, "measures_played": played, "measures_total": 10, "duration_s": 90}

    plays = [play(1, fix=6), play(2, fix=1, played=5), play(3, fix=3), play(7, "B", fix=1), play(8, "B", hour="23:30:00")]
    lessons = [{"review": [{"goal": 3, "played": 3}, {"goal": None, "played": 0}]}, {"review": [{"goal": 3, "played": 2}]}, {"review": []}]
    v, now = badges.counts(plays, lessons, today=date(2026, 12, 10))
    # 8. 12. ve 23:30 UTC je v Praze už 9. 12.
    assert v == {"streak": 3, "goals": 1, "improved": 1, "clean": 1, "plays": 5, "loyal": 3, "pieces": 2, "minutes": 7} and now == 1
    o = {b["key"]: b for b in badges.overview(v, {"plays": 2})}
    assert (o["streak"]["level"], o["streak"]["next"]) == (1, 7)
    assert (o["plays"]["level"], o["plays"]["next"]) == (2, 100)  # získaný stupeň zůstává
    assert badges.counts([], [], date(2026, 12, 10))[1] == 0


@pytest.mark.parametrize("preset", ["beginner", "strict"])
def test_one_slip_is_one_mistake(tmp_path, preset):
    """Jedno zaváhání, špatný tón nebo ticho se nahlásí jednou, ne podruhé u další noty nebo jako tempo taktu."""
    xml = os.path.join(SCORES, "valcik_amoll.musicxml")
    sc = load_score(xml, 80)

    def run(change):
        ev = [[0.3 + n.start_s, 0.3 + n.start_s + n.dur_s, n.midi, n.midi] for n in sc.notes]
        change(ev)
        _play_events(str(tmp_path / "a.wav"), ev)
        r = analyze(xml, str(tmp_path / "a.wav"), tempo_bpm=80, thresholds=PRESETS[preset])
        return [d for m in r["measures"] for d in m["details"]] + r["clean"]

    def where(d):
        return d["kind"], d["measure_idx"], d["note_index"]

    def held_too_long(k):
        def f(ev):  # další nota přijde pozdě a hned se to srovná
            ev[k][1] += 0.36
            ev[k + 1][0] += 0.36

        return f

    def wrong(k):
        def f(ev):
            ev[k][2] = ev[k][3] = ev[k][2] + 2

        return f

    at = lambda k: (sc.notes[k].measure_idx, sc.notes[k].note_index)  # noqa: E731
    for k in (5, 9):
        assert [where(d) for d in run(held_too_long(k))] == [("late", *at(k + 1))], k
    for k in (11, 13):
        assert [where(d) for d in run(wrong(k))] == [("wrong", *at(k))], k
    assert [where(d) for d in run(lambda ev: ev.pop(7))] == [("missing", *at(7))]


def test_checks_are_separate(tmp_path):
    """Každá kontrola hlásí jen svoje chyby a uložený průběh tónu dá stejný výsledek."""
    xml = os.path.join(SCORES, "valcik_amoll.musicxml")
    sc = load_score(xml, 80)
    ev = [[0.3 + n.start_s, 0.3 + n.start_s + n.dur_s, n.midi, n.midi] for n in sc.notes]
    ev[5][2] = ev[5][3] = ev[5][2] - 0.5  # falešně
    ev[9][1] += 0.36  # další nota pozdě
    ev[10][0] += 0.36
    ev[13][2] = ev[13][3] = ev[13][2] + 2  # jiný tón
    ev.pop(17)  # vynechaná
    wav, cache = str(tmp_path / "a.wav"), str(tmp_path / "a.npz")
    _play_events(wav, ev)

    def kinds(*on, cached=True):
        th = {**PRESETS["beginner"], "skip": [k for k in ("notes", "pitch", "rhythm", "tempo", "clean") if k not in on]}
        r = analyze(xml, wav, tempo_bpm=80, thresholds=th, track_cache=cache if cached else None)
        assert not r["mismatch"] and r["checks"] == list(on)
        return [d["kind"] for m in r["measures"] for d in m["details"]]

    full = ("notes", "pitch", "rhythm", "tempo", "clean")
    assert kinds(*full, cached=False) == ["low", "late", "wrong", "missing"] == kinds(*full) == kinds(*full)
    assert kinds("notes") == ["wrong", "missing"]
    assert kinds("pitch") == ["low"]
    assert kinds("rhythm") == ["late"]
    assert kinds("notes", "pitch") == ["low", "wrong", "missing"]
    assert kinds("clean") == []
    with open(cache, "wb") as f:  # poškozený soubor nevadí
        f.write(b"x")
    assert kinds("notes") == ["wrong", "missing"]


def test_levels_per_check():
    from zus.evaluate import mixed_preset

    th = mixed_preset("beginner", {"pitch": "strict"})
    assert (th["cents_ok"], th["rhythm_ok_beat"], th["warn_min"]) == (PRESETS["strict"]["cents_ok"], PRESETS["beginner"]["rhythm_ok_beat"], PRESETS["beginner"]["warn_min"])
