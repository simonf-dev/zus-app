"""Webový backend: úkoly, nahrávky, fronta analýz.

Spuštění:  uvicorn zus.app:app --host 0.0.0.0 --port 8000
Proměnné:  ZUS_DATA_DIR (./data), ZUS_WORKERS (1), ZUS_STATIC_DIR (../frontend/dist),
           ZUS_ADMIN_KEY (klíč správce: přehled, žáci, zakládání úkolů; bez něj se vygeneruje do DATA_DIR/admin_key
           a vypíše do logu při startu),
           ZUS_PITCH_BACKEND (auto|crepe|pyin), ZUS_CREPE_MODEL (tiny|full)
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import secrets
import shutil
import uuid
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from .db import DB
from .evaluate import CHECKS, PRESETS

log = logging.getLogger("zus")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DATA_DIR = os.path.abspath(os.environ.get("ZUS_DATA_DIR", "./data"))
WORKERS = int(os.environ.get("ZUS_WORKERS", "1"))
STATIC_DIR = os.path.abspath(os.environ.get("ZUS_STATIC_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist")))
PITCH_BACKEND = os.environ.get("ZUS_PITCH_BACKEND", "auto")
CREPE_MODEL = os.environ.get("ZUS_CREPE_MODEL", "tiny")
DEMO_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "demo")
LIBRARY_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "library")
with open(os.path.join(LIBRARY_DIR, "index.json"), encoding="utf-8") as _f:
    LIBRARY = {p["id"]: p for p in json.load(_f)}  # volné skladby přibalené k aplikaci
DEMO = {  # žák -> (nahrávka, před kolika dny)
    "Anička (ukázka)": [("4-mix.m4a", 5), ("1-ciste.m4a", 1)],
    "Matěj (ukázka)": [("3-rytmus.m4a", 3), ("2-intonace.m4a", 0)],
}
MAX_AUDIO_BYTES = 60 * 1024 * 1024
MAX_SCORE_BYTES = 10 * 1024 * 1024
AUDIO_EXT = {".webm", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".mp4", ".mp3", ".aac", ".flac"}

db = DB(os.path.join(DATA_DIR, "zus.sqlite"))


def _load_admin_key() -> str:
    key = os.environ.get("ZUS_ADMIN_KEY", "").strip()
    if key:
        return key
    path = os.path.join(DATA_DIR, "admin_key")
    try:
        with open(path, encoding="utf-8") as f:
            key = f.read().strip()
    except FileNotFoundError:
        pass
    if not key:
        key = secrets.token_urlsafe(16)
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.write(key)
    log.info("Klíč do přehledu /admin: %s", key)
    return key


ADMIN_KEY = _load_admin_key()


# ---------------------------------------------------------------------------
# Fronta analýz
# ---------------------------------------------------------------------------


def _run_analysis(musicxml: str, audio: str, tempo: float, thresholds: dict, backend: str, model: str) -> dict:
    """Běží v samostatném procesu (CPU, torch). Model zůstává načtený mezi úlohami."""
    from .audio import transcode_for_playback
    from .pipeline import analyze

    res = analyze(musicxml, audio, tempo_bpm=tempo, thresholds=thresholds, backend=backend, model=model)
    try:
        transcode_for_playback(audio, playback_path(audio))
    except Exception:  # noqa: BLE001 – přehrávání pak použije originál
        log.exception("převod pro přehrávání selhal")
    return res


def _warmup() -> bool:
    """Načte torch/CREPE a zkompiluje DP v procesu workeru, ať první žák nečeká ~20 s."""
    import numpy as np

    from .align import align
    from .pitch import track

    sr = 16000
    t = np.arange(sr) / sr
    y = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    tr = track(y, sr, backend=PITCH_BACKEND, model=CREPE_MODEL)
    align(tr.midi, tr.conf, np.array([69.0, 71.0]), np.zeros(len(tr.midi)), np.array([0.5, 0.5]), 0.01)
    return True


def playback_path(audio_path: str) -> str:
    return os.path.splitext(audio_path)[0] + ".play.m4a"


class Worker:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[str] = asyncio.Queue()
        self.pool: ProcessPoolExecutor | None = None
        self.tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        import multiprocessing as mp

        self.pool = ProcessPoolExecutor(max_workers=WORKERS, mp_context=mp.get_context("spawn"))
        for sid in db.pending_submissions():  # po restartu dokončit rozpracované
            db.set_status(sid, "queued")
            self.queue.put_nowait(sid)
        self.tasks = [asyncio.create_task(self._loop()) for _ in range(WORKERS)]
        loop = asyncio.get_running_loop()
        for _ in range(WORKERS):
            fut = loop.run_in_executor(self.pool, _warmup)
            fut.add_done_callback(lambda f: f.exception() and log.warning("zahřátí workeru selhalo: %s", f.exception()))

    async def stop(self) -> None:
        for t in self.tasks:
            t.cancel()
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)

    def submit(self, sid: str) -> None:
        self.queue.put_nowait(sid)

    async def _loop(self) -> None:
        loop = asyncio.get_running_loop()
        while True:
            sid = await self.queue.get()
            try:
                sub = db.submission(sid)
                if sub is None:
                    continue
                a = db.assignment_by("id", sub["assignment_id"])
                db.set_status(sid, "processing")
                res = await loop.run_in_executor(self.pool, _run_analysis, a["musicxml_path"], sub["audio_path"], a["tempo_bpm"], _current_thresholds(a), PITCH_BACKEND, CREPE_MODEL)
                db.set_result(sid, res)
                log.info("analýza %s hotová za %.1f s: %s", sid, res["timings_s"]["total"], res["summary"]["text"])
            except Exception as e:  # noqa: BLE001
                log.exception("analýza %s selhala", sid)
                db.set_status(sid, "failed", _user_error(e))
            finally:
                self.queue.task_done()


def _current_thresholds(a: dict) -> dict:
    """Prahy podle dnešní podoby úrovně; vlastní meze a vypnuté části zůstávají z úkolu."""
    th = a["thresholds"]
    if "custom" not in th or a["preset"] not in PRESETS:
        return th
    keep = {k: th[k] for k in ("skip", "custom") if k in th}
    if th["custom"]:
        keep.update(cents_ok=th["cents_ok"], cents_err=th["cents_err"])
    return {**PRESETS[a["preset"]], **keep}


def _user_error(e: Exception) -> str:
    msg = str(e)
    if isinstance(e, ValueError) and msg:
        return msg
    return "Analýza se nepovedla. Zkuste nahrávku pořídit znovu."


worker = Worker()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await worker.start()
    yield
    await worker.stop()


app = FastAPI(title="ZUŠ cvičení", lifespan=lifespan)


@app.middleware("http")
async def privacy_headers(request: Request, call_next):
    """Přístupové tokeny jsou v URL: neposílat je v Refereru a neindexovat."""
    resp = await call_next(request)
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


# ---------------------------------------------------------------------------
# Úkoly
# ---------------------------------------------------------------------------


def _read_score_upload(name: str, data: bytes) -> bytes:
    """Vrací nekomprimované MusicXML (OSMD i music21 si s ním poradí)."""
    if name.lower().endswith(".mxl") or data[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = None
            try:
                import xml.etree.ElementTree as ET

                cont = ET.fromstring(z.read("META-INF/container.xml"))
                rf = cont.find(".//{*}rootfile")
                root = rf.get("full-path") if rf is not None else None
            except KeyError:
                pass
            if root is None:
                root = next(n for n in z.namelist() if n.endswith((".xml", ".musicxml")) and not n.startswith("META-INF"))
            return z.read(root)
    return data


def _public(a: dict, request: Request, teacher: bool) -> dict:
    base = str(request.base_url).rstrip("/")
    out = {
        "title": a["title"],
        "tempo_bpm": a["tempo_bpm"],
        "beats_per_measure": a["beats_per_measure"],
        "preset": a["preset"],
        "thresholds": a["thresholds"],
        "n_notes": a["n_notes"],
        "created_at": a["created_at"],
    }
    if teacher:
        out["teacher_url"] = f"{base}/ucitel/{a['teacher_token']}"
        out["teacher_token"] = a["teacher_token"]
        out["students"] = [{"id": p["student_id"], "name": p["student_name"], "url": f"{base}/zak/{p['token']}"} for p in db.assigned("assignment_id", a["id"])]
    return out


def _admin(x_admin_key: str = Header("")) -> None:
    if not secrets.compare_digest(unquote(x_admin_key).encode(), ADMIN_KEY.encode()):
        raise HTTPException(401, "Neplatný klíč.")


@app.get("/api/library")
def library_list():
    return list(LIBRARY.values())


@app.get("/api/presets")
def presets():
    return PRESETS


@app.post("/api/assignments", dependencies=[Depends(_admin)])
async def create_assignment(
    request: Request,
    title: str = Form(...),
    musicxml: UploadFile | None = File(None),
    library: str = Form(""),
    tempo_bpm: float | None = Form(None),
    preset: str = Form("beginner"),
    cents_ok: float | None = Form(None),
    cents_err: float | None = Form(None),
    skip: list[str] = Form([]),
    students: list[str] = Form([]),
):
    title = title.strip()[:200]
    if not title:
        raise HTTPException(400, "Chybí název úkolu.")
    th = _thresholds(preset, cents_ok, cents_err, skip)
    if tempo_bpm is not None and not (20 <= tempo_bpm <= 300):
        raise HTTPException(400, "Tempo musí být mezi 20 a 300.")
    if library:
        if library not in LIBRARY:
            raise HTTPException(400, "Skladba v knihovně není.")
        with open(os.path.join(LIBRARY_DIR, library + ".musicxml"), "rb") as f:
            xml = f.read()
    elif musicxml is None:
        raise HTTPException(400, "Vyberte skladbu z knihovny nebo nahrajte vlastní noty.")
    else:
        raw = await musicxml.read(MAX_SCORE_BYTES + 1)
        if len(raw) > MAX_SCORE_BYTES:
            raise HTTPException(413, "Soubor s notami je příliš velký.")
        try:
            xml = _read_score_upload(musicxml.filename or "", raw)
        except Exception:
            raise HTTPException(400, "Soubor .mxl se nepodařilo rozbalit.")
    aid = await asyncio.to_thread(_store_assignment, title, xml, tempo_bpm, preset, th)
    for student_id in students:
        if db.student_by("id", student_id):
            db.assign(aid, student_id, secrets.token_urlsafe(16))
    return _public(db.assignment_by("id", aid), request, teacher=True)


def _thresholds(preset: str, cents_ok: float | None = None, cents_err: float | None = None, skip: list[str] | None = None) -> dict:
    """Prahy hodnocení z úrovně, vlastních mezí intonace a vypnutých částí hodnocení."""
    if preset not in PRESETS:
        raise HTTPException(400, "Neznámá úroveň hodnocení.")
    th = {**PRESETS[preset], "skip": [c for c in CHECKS if c in (skip or [])], "custom": cents_ok is not None or cents_err is not None}
    if len(th["skip"]) == len(CHECKS):
        raise HTTPException(400, "Vyberte aspoň jednu věc, která se má hodnotit.")
    if cents_ok is not None:
        th["cents_ok"] = float(cents_ok)
    if cents_err is not None:
        th["cents_err"] = float(cents_err)
    if th["cents_err"] < th["cents_ok"]:
        raise HTTPException(400, "Práh chyby musí být větší než práh „v pořádku“.")
    return th


def _store_assignment(title: str, xml: bytes, tempo_bpm: float | None, preset: str, th: dict) -> str:
    """Uloží noty a založí úkol, vrací jeho id."""
    aid = uuid.uuid4().hex
    adir = os.path.join(DATA_DIR, "assignments", aid)
    os.makedirs(adir, exist_ok=True)
    path = os.path.join(adir, "score.musicxml")
    with open(path, "wb") as f:
        f.write(xml)

    from .score import load_score

    try:
        sc = load_score(path, tempo_bpm)
    except Exception:
        _rmtree(adir)
        raise HTTPException(400, "Soubor se nepodařilo přečíst jako MusicXML.")
    if not sc.notes:
        _rmtree(adir)
        raise HTTPException(400, "V notách nejsou žádné noty.")

    durs = Counter(round(m["dur_q"], 3) for m in sc.measures)
    bpm_measure = durs.most_common(1)[0][0] / sc.beat_q if durs else 4

    a = dict(
        id=aid,
        title=title,
        musicxml_path=path,
        tempo_bpm=round(sc.tempo_qpm / sc.beat_q, 2),
        beats_per_measure=bpm_measure,
        preset=preset,
        thresholds=th,
        student_token=secrets.token_urlsafe(16),
        teacher_token=secrets.token_urlsafe(20),
        n_notes=len(sc.notes),
    )
    db.create_assignment(**a)
    return aid


def _assignment(role: str, token: str) -> dict:
    if role == "student" and (pair := db.assigned("token", token)):
        a = db.assignment_by("id", pair[0]["assignment_id"])
        return {**a, "student": pair[0]}
    a = db.assignment_by("teacher_token" if role == "teacher" else "student_token", token)
    if a is None:
        raise HTTPException(404, "Úkol neexistuje.")
    return a


@app.get("/api/student/{token}")
def student_assignment(token: str, request: Request):
    a = _assignment("student", token)
    out = _public(a, request, teacher=False)
    if p := a.get("student"):
        out["student"] = {"name": p["student_name"], "home_token": p["home_token"]}
        out["submissions"] = [s for s in db.submissions(a["id"]) if s["student_id"] == p["student_id"]]
    return out


@app.get("/api/pupil/{token}")
def pupil_home(token: str):
    """Osobní stránka žáka: všechny jeho úkoly."""
    st = db.student_by("token", token)
    if st is None:
        raise HTTPException(404, "Odkaz neplatí.")
    keys = ("token", "title", "tempo_bpm", "n_submissions", "last_submission_at")
    return {"name": st["name"], "assignments": [{k: p[k] for k in keys} for p in db.assigned("student_id", st["id"])]}


@app.get("/api/teacher/{token}")
def teacher_assignment(token: str, request: Request):
    a = _assignment("teacher", token)
    out = _public(a, request, teacher=True)
    out["submissions"] = db.submissions(a["id"])
    return out


@app.post("/api/teacher/{token}/settings")
async def assignment_settings(token: str, preset: str = Form(...), cents_ok: float | None = Form(None), cents_err: float | None = Form(None), skip: list[str] = Form([])):
    """Změní přísnost úkolu a znovu vyhodnotí všechny jeho nahrávky."""
    a = _assignment("teacher", token)
    db.set_assignment_rating(a["id"], preset, _thresholds(preset, cents_ok, cents_err, skip))
    subs = db.submissions(a["id"])
    for s in subs:
        db.set_status(s["id"], "queued")
        worker.submit(s["id"])
    return {"requeued": len(subs)}


@app.get("/api/{role}/{token}/score")
def score_file(role: str, token: str):
    a = _assignment(_role(role), token)
    return FileResponse(a["musicxml_path"], media_type="application/vnd.recordare.musicxml+xml")


def _role(role: str) -> str:
    if role not in ("student", "teacher"):
        raise HTTPException(404)
    return role


# ---------------------------------------------------------------------------
# Nahrávky
# ---------------------------------------------------------------------------


@app.post("/api/student/{token}/submissions")
async def upload(token: str, audio: UploadFile = File(...)):
    a = _assignment("student", token)
    ext = os.path.splitext(audio.filename or "")[1].lower()
    if ext not in AUDIO_EXT:
        ct = (audio.content_type or "").split(";")[0]
        ext = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3"}.get(ct, ".webm")
    sid = uuid.uuid4().hex
    sdir = os.path.join(DATA_DIR, "assignments", a["id"], "submissions")
    os.makedirs(sdir, exist_ok=True)
    path = os.path.join(sdir, sid + ext)
    size = 0
    with open(path, "wb") as f:
        while chunk := await audio.read(1 << 20):
            size += len(chunk)
            if size > MAX_AUDIO_BYTES:
                f.close()
                os.remove(path)
                raise HTTPException(413, "Nahrávka je příliš dlouhá.")
            f.write(chunk)
    if size < 1000:
        os.remove(path)
        raise HTTPException(400, "Nahrávka je prázdná.")
    db.create_submission(sid, a["id"], path, a["student"]["student_id"] if a.get("student") else None)
    worker.submit(sid)
    return {"id": sid, "status": "queued"}


def _submission(a: dict, sid: str) -> dict | None:
    """Nahrávka úkolu; žák s osobním odkazem se dostane jen ke svým."""
    s = db.submission(sid, a["id"])
    if s and a.get("student") and s["student_id"] != a["student"]["student_id"]:
        return None
    return s


def _sub_public(s: dict) -> dict:
    out = {k: s[k] for k in ("id", "created_at", "status", "error", "summary", "duration_s")}
    out["result"] = s.get("result")
    if s["status"] in ("queued", "processing"):
        out["queue_position"] = worker.queue.qsize()
    return out


@app.get("/api/{role}/{token}/submissions/{sid}")
def submission(role: str, token: str, sid: str):
    a = _assignment(_role(role), token)
    s = _submission(a, sid)
    if s is None:
        raise HTTPException(404, "Nahrávka neexistuje.")
    return _sub_public(s)


@app.get("/api/{role}/{token}/submissions/{sid}/audio")
def submission_audio(role: str, token: str, sid: str):
    a = _assignment(_role(role), token)
    s = _submission(a, sid)
    if s is None or not os.path.exists(s["audio_path"]):
        raise HTTPException(404)
    play = playback_path(s["audio_path"])
    if os.path.exists(play):
        return FileResponse(play, media_type="audio/mp4")
    ext = os.path.splitext(s["audio_path"])[1]
    media = {".webm": "audio/webm", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(ext, "application/octet-stream")
    return FileResponse(s["audio_path"], media_type=media)


@app.delete("/api/teacher/{token}/submissions/{sid}")
def delete_submission(token: str, sid: str):
    a = _assignment("teacher", token)
    s = _submission(a, sid)
    if s is None:
        raise HTTPException(404)
    _remove_audio(s["audio_path"])
    db.delete_submission(sid)
    return {"ok": True}


def _remove_audio(path: str) -> None:
    for p in (path, playback_path(path)):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# Přehled (admin)
# ---------------------------------------------------------------------------


def _student_public(s: dict, request: Request) -> dict:
    out = {k: v for k, v in s.items() if k != "token"}
    out["url"] = f"{str(request.base_url).rstrip('/')}/moje/{s['token']}"
    return out


@app.post("/api/admin/students", dependencies=[Depends(_admin)])
def admin_create_student(name: str = Form(...)):
    name = " ".join(name.split())[:100]
    if not name:
        raise HTTPException(400, "Chybí jméno žáka.")
    if db.student_by("name", name):
        raise HTTPException(400, "Žák s tímto jménem už existuje.")
    return {"id": _new_student(name)}


def _new_student(name: str) -> str:
    sid = uuid.uuid4().hex
    db.create_student(sid, name, secrets.token_urlsafe(16))
    return sid


def _student(sid: str) -> dict:
    s = db.student_by("id", sid)
    if s is None:
        raise HTTPException(404, "Žák neexistuje.")
    return s


@app.get("/api/admin/students/{sid}", dependencies=[Depends(_admin)])
def admin_student(sid: str, request: Request):
    s = _student(sid)
    mine = db.assigned("student_id", sid)
    ids = {p["assignment_id"] for p in mine}
    return {
        "student": _student_public(s, request),
        "assignments": [{"title": p["title"], "tempo_bpm": p["tempo_bpm"], "teacher_token": p["teacher_token"], "n_submissions": p["n_submissions"], "last_submission_at": p["last_submission_at"]} for p in mine],
        "available": [{"id": a["id"], "title": a["title"]} for a in db.assignments() if a["id"] not in ids],
        "submissions": db.submission_list(student_id=sid),
    }


@app.post("/api/admin/students/{sid}/assignments", dependencies=[Depends(_admin)])
def admin_assign(sid: str, assignment_id: str = Form(...)):
    _student(sid)
    if db.assignment_by("id", assignment_id) is None:
        raise HTTPException(404, "Úkol neexistuje.")
    db.assign(assignment_id, sid, secrets.token_urlsafe(16))
    return {"ok": True}


@app.delete("/api/admin/students/{sid}", dependencies=[Depends(_admin)])
def admin_delete_student(sid: str):
    _student(sid)
    for path in db.delete_student(sid):
        _remove_audio(path)
    return {"ok": True}


@app.get("/api/admin/overview", dependencies=[Depends(_admin)])
def admin_overview(request: Request):
    assignments = []
    for a in db.assignments():
        out = _public(a, request, teacher=True)
        out.update(id=a["id"], n_submissions=a["n_submissions"], last_submission_at=a["last_submission_at"])
        assignments.append(out)
    return {"stats": db.stats(), "assignments": assignments, "recent": db.submission_list(limit=20), "students": [_student_public(s, request) for s in db.students()]}


@app.post("/api/admin/demo", dependencies=[Depends(_admin)])
async def admin_demo():
    """Založí ukázkový úkol a dva žáky se syntetickými nahrávkami (data nahrání jsou smyšlená)."""
    with open(os.path.join(DEMO_DIR, "valcik.musicxml"), "rb") as f:
        aid = await asyncio.to_thread(_store_assignment, "Ukázka: Valčík a moll", f.read(), None, "beginner", _thresholds("beginner"))
    sdir = os.path.join(DATA_DIR, "assignments", aid, "submissions")
    os.makedirs(sdir, exist_ok=True)
    for name, files in DEMO.items():
        st = db.student_by("name", name)
        student_id = st["id"] if st else _new_student(name)
        db.assign(aid, student_id, secrets.token_urlsafe(16))
        for file, days_ago in files:
            sid = uuid.uuid4().hex
            path = os.path.join(sdir, sid + ".m4a")
            shutil.copyfile(os.path.join(DEMO_DIR, file), path)
            when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
            db.create_submission(sid, aid, path, student_id, when)
            worker.submit(sid)
    return {"ok": True}


@app.delete("/api/admin/assignments/{aid}", dependencies=[Depends(_admin)])
def admin_delete_assignment(aid: str):
    a = db.assignment_by("id", aid)
    if a is None:
        raise HTTPException(404, "Úkol neexistuje.")
    db.delete_assignment(a["id"])
    _rmtree(os.path.dirname(a["musicxml_path"]))
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True, "queue": worker.queue.qsize()}


# ---------------------------------------------------------------------------
# Frontend (SPA)
# ---------------------------------------------------------------------------


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    if path.startswith("api/"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    full = os.path.abspath(os.path.join(STATIC_DIR, path))
    if path and full.startswith(STATIC_DIR + os.sep) and os.path.isfile(full):
        return FileResponse(full)
    index = os.path.join(STATIC_DIR, "index.html")
    if os.path.exists(index):
        return FileResponse(index, headers={"Cache-Control": "no-cache"})
    return HTMLResponse("<h1>Frontend není sestavený</h1><p>Spusťte <code>npm run build</code> ve složce frontend.</p>", status_code=503)


@app.exception_handler(HTTPException)
async def http_error(_req: Request, exc: HTTPException):
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)


def _rmtree(p: str) -> None:
    shutil.rmtree(p, ignore_errors=True)


