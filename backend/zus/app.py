"""Webový backend: úkoly, nahrávky, fronta analýz.

Spuštění:  uvicorn zus.app:app --host 0.0.0.0 --port 8000
Proměnné:  ZUS_DATA_DIR (./data), ZUS_WORKERS (1), ZUS_STATIC_DIR (../frontend/dist),
           ZUS_CREATE_KEY (pokud je nastaven, vytvoření úkolu vyžaduje tento klíč),
           ZUS_ADMIN_KEY (klíč do přehledu /admin; bez něj se vygeneruje do DATA_DIR/admin_key
           a vypíše do logu při startu),
           ZUS_PITCH_BACKEND (auto|crepe|pyin), ZUS_CREPE_MODEL (tiny|full)
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import secrets
import uuid
import zipfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from urllib.parse import unquote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from .db import DB
from .evaluate import PRESETS

log = logging.getLogger("zus")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

DATA_DIR = os.path.abspath(os.environ.get("ZUS_DATA_DIR", "./data"))
WORKERS = int(os.environ.get("ZUS_WORKERS", "1"))
STATIC_DIR = os.path.abspath(os.environ.get("ZUS_STATIC_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "dist")))
CREATE_KEY = os.environ.get("ZUS_CREATE_KEY") or None
PITCH_BACKEND = os.environ.get("ZUS_PITCH_BACKEND", "auto")
CREPE_MODEL = os.environ.get("ZUS_CREPE_MODEL", "tiny")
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
                res = await loop.run_in_executor(self.pool, _run_analysis, a["musicxml_path"], sub["audio_path"], a["tempo_bpm"], a["thresholds"], PITCH_BACKEND, CREPE_MODEL)
                db.set_result(sid, res)
                log.info("analýza %s hotová za %.1f s: %s", sid, res["timings_s"]["total"], res["summary"]["text"])
            except Exception as e:  # noqa: BLE001
                log.exception("analýza %s selhala", sid)
                db.set_status(sid, "failed", _user_error(e))
            finally:
                self.queue.task_done()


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
        "student_url": f"{base}/zak/{a['student_token']}",
    }
    if teacher:
        out["teacher_url"] = f"{base}/ucitel/{a['teacher_token']}"
        out["student_token"] = a["student_token"]
        out["teacher_token"] = a["teacher_token"]
    return out


@app.get("/api/presets")
def presets():
    return PRESETS


@app.post("/api/assignments")
async def create_assignment(
    request: Request,
    title: str = Form(...),
    musicxml: UploadFile = File(...),
    tempo_bpm: float | None = Form(None),
    preset: str = Form("beginner"),
    cents_ok: float | None = Form(None),
    cents_err: float | None = Form(None),
    create_key: str | None = Form(None),
):
    if CREATE_KEY and not secrets.compare_digest(create_key or "", CREATE_KEY):
        raise HTTPException(403, "Neplatný klíč pro vytvoření úkolu.")
    title = title.strip()[:200]
    if not title:
        raise HTTPException(400, "Chybí název úkolu.")
    if preset not in PRESETS:
        raise HTTPException(400, "Neznámá předvolba.")
    if tempo_bpm is not None and not (20 <= tempo_bpm <= 300):
        raise HTTPException(400, "Tempo musí být mezi 20 a 300.")
    raw = await musicxml.read(MAX_SCORE_BYTES + 1)
    if len(raw) > MAX_SCORE_BYTES:
        raise HTTPException(413, "Soubor s notami je příliš velký.")
    try:
        xml = _read_score_upload(musicxml.filename or "", raw)
    except Exception:
        raise HTTPException(400, "Soubor .mxl se nepodařilo rozbalit.")

    aid = uuid.uuid4().hex
    adir = os.path.join(DATA_DIR, "assignments", aid)
    os.makedirs(adir, exist_ok=True)
    path = os.path.join(adir, "score.musicxml")
    with open(path, "wb") as f:
        f.write(xml)

    from .score import load_score

    try:
        sc = await asyncio.to_thread(load_score, path, tempo_bpm)
    except Exception:
        _rmtree(adir)
        raise HTTPException(400, "Soubor se nepodařilo přečíst jako MusicXML.")
    if not sc.notes:
        _rmtree(adir)
        raise HTTPException(400, "V notách nejsou žádné noty.")

    th = dict(PRESETS[preset])
    if cents_ok is not None:
        th["cents_ok"] = float(cents_ok)
    if cents_err is not None:
        th["cents_err"] = float(cents_err)
    if th["cents_err"] < th["cents_ok"]:
        raise HTTPException(400, "Práh chyby musí být větší než práh „v pořádku“.")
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
    return _public(db.assignment_by("id", aid), request, teacher=True)


def _assignment(role: str, token: str) -> dict:
    a = db.assignment_by("teacher_token" if role == "teacher" else "student_token", token)
    if a is None:
        raise HTTPException(404, "Úkol neexistuje.")
    return a


@app.get("/api/student/{token}")
def student_assignment(token: str, request: Request):
    return _public(_assignment("student", token), request, teacher=False)


@app.get("/api/teacher/{token}")
def teacher_assignment(token: str, request: Request):
    a = _assignment("teacher", token)
    out = _public(a, request, teacher=True)
    out["submissions"] = db.submissions(a["id"])
    return out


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
    db.create_submission(sid, a["id"], path)
    worker.submit(sid)
    return {"id": sid, "status": "queued"}


def _sub_public(s: dict) -> dict:
    out = {k: s[k] for k in ("id", "created_at", "status", "error", "summary", "duration_s")}
    out["result"] = s.get("result")
    if s["status"] in ("queued", "processing"):
        out["queue_position"] = worker.queue.qsize()
    return out


@app.get("/api/{role}/{token}/submissions/{sid}")
def submission(role: str, token: str, sid: str):
    a = _assignment(_role(role), token)
    s = db.submission(sid, a["id"])
    if s is None:
        raise HTTPException(404, "Nahrávka neexistuje.")
    return _sub_public(s)


@app.get("/api/{role}/{token}/submissions/{sid}/audio")
def submission_audio(role: str, token: str, sid: str):
    a = _assignment(_role(role), token)
    s = db.submission(sid, a["id"])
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
    s = db.submission(sid, a["id"])
    if s is None:
        raise HTTPException(404)
    for p in (s["audio_path"], playback_path(s["audio_path"])):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass
    db.delete_submission(sid)
    return {"ok": True}


# ---------------------------------------------------------------------------
# Přehled (admin)
# ---------------------------------------------------------------------------


def _admin(x_admin_key: str = Header("")) -> None:
    if not secrets.compare_digest(unquote(x_admin_key).encode(), ADMIN_KEY.encode()):
        raise HTTPException(401, "Neplatný klíč.")


@app.get("/api/admin/overview", dependencies=[Depends(_admin)])
def admin_overview(request: Request):
    assignments = []
    for a in db.assignments():
        out = _public(a, request, teacher=True)
        out.update(id=a["id"], n_submissions=a["n_submissions"], last_submission_at=a["last_submission_at"])
        assignments.append(out)
    return {"stats": db.stats(), "assignments": assignments, "recent": db.recent_submissions(20)}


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
    import shutil

    shutil.rmtree(p, ignore_errors=True)


