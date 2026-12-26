"""Webový backend: úkoly, nahrávky, fronta analýz.

Spuštění:  uvicorn zus.app:app --host 0.0.0.0 --port 8000
Proměnné:  ZUS_DATA_DIR (./data), ZUS_WORKERS (1), ZUS_STATIC_DIR (../frontend/dist),
           ZUS_PITCH_BACKEND (auto|crepe|pyin), ZUS_CREPE_MODEL (tiny|full)

Účty: při prvním startu vznikne učitel `admin` a žák `zak`, oba s heslem DEFAULT_PASSWORD. Heslo se mění v appce.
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
from datetime import date, datetime, timedelta, timezone

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import auth, badges
from .db import DB, now
from .pdf import is_pdf, page_count, page_path, render as render_pdf
from .evaluate import CHECKS, LEVEL_KEYS, PRESETS, mixed_preset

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
    "Matěj (ukázka)": [("4-mix.m4a", 5), ("3-rytmus.m4a", 3), ("1-ciste.m4a", 1), ("2-intonace.m4a", 0)],
}
DEFAULT_PASSWORD = "zus"
DEFAULT_STUDENT = "Matěj (ukázka)"
RECENT = 200
SESSION_COOKIE = "zus_session"
SESSION_DAYS = 180
MIN_PASSWORD = 6
MAX_AUDIO_BYTES = 60 * 1024 * 1024
MAX_SCORE_BYTES = 10 * 1024 * 1024
AUDIO_EXT = {".webm", ".ogg", ".oga", ".opus", ".wav", ".m4a", ".mp4", ".mp3", ".aac", ".flac"}

db = DB(os.path.join(DATA_DIR, "zus.sqlite"))


def _seed_accounts() -> None:
    """První start: učitel a jeden žák s výchozím heslem."""
    if db.account_by("role", "teacher"):
        return
    db.create_account(uuid.uuid4().hex, "admin", auth.hash_password(DEFAULT_PASSWORD), "teacher", is_default=True)
    st = db.student_by("name", DEFAULT_STUDENT)
    student_id = st["id"] if st else _new_student(DEFAULT_STUDENT)
    db.create_account(uuid.uuid4().hex, "zak", auth.hash_password(DEFAULT_PASSWORD), "student", student_id, is_default=True)
    log.info("založeny účty admin a zak s výchozím heslem")


def _new_student(name: str) -> str:
    sid = uuid.uuid4().hex
    db.create_student(sid, name, secrets.token_urlsafe(16))
    return sid


def _own_assignments() -> None:
    """Převod na úkoly jen pro jednoho žáka: sdílené úkoly se rozdělí, vlastní noty se přesunou do skladeb."""
    bundled = set()
    for folder in (LIBRARY_DIR, DEMO_DIR):
        for name in os.listdir(folder):
            if name.endswith(".musicxml"):
                with open(os.path.join(folder, name), "rb") as f:
                    bundled.add(f.read())
    pieces: dict[bytes, str] = {}
    for a in db.assignments():
        with open(a["musicxml_path"], "rb") as f:
            xml = f.read()
        sample = a.get("sample_path")  # den stará podoba, kdy ukázka patřila k úkolu
        if xml not in bundled or sample:
            if xml not in pieces:
                pid = uuid.uuid4().hex
                pdir = os.path.join(DATA_DIR, "pieces", pid)
                os.makedirs(pdir, exist_ok=True)
                shutil.copyfile(a["musicxml_path"], os.path.join(pdir, "score.musicxml"))
                if sample and os.path.exists(sample):
                    shutil.copyfile(sample, os.path.join(pdir, "sample.m4a"))
                    sample = os.path.join(pdir, "sample.m4a")
                else:
                    sample = None
                db.create_piece(pid, a["title"], os.path.join(pdir, "score.musicxml"), a["tempo_bpm"], sample)
                pieces[xml] = pid
            db.update_assignment(a["id"], piece_id=pieces[xml])
            a["piece_id"] = pieces[xml]
        for pair in db.assigned("assignment_id", a["id"])[1:]:
            aid = uuid.uuid4().hex
            adir = os.path.join(DATA_DIR, "assignments", aid)
            os.makedirs(os.path.join(adir, "submissions"), exist_ok=True)
            score = os.path.join(adir, "score.musicxml")
            shutil.copyfile(a["musicxml_path"], score)
            moved = {}
            for sub in db.submissions(a["id"]):
                if sub["student_id"] != pair["student_id"]:
                    continue
                moved[sub["id"]] = os.path.join(adir, "submissions", os.path.basename(sub["audio_path"]))
                for src, dst in ((sub["audio_path"], moved[sub["id"]]), (playback_path(sub["audio_path"]), playback_path(moved[sub["id"]]))):
                    if os.path.exists(src):
                        shutil.copyfile(src, dst)
            old = {sub["id"]: sub["audio_path"] for sub in db.submissions(a["id"])}
            new = dict(id=aid, musicxml_path=score, student_token=secrets.token_urlsafe(16), teacher_token=secrets.token_urlsafe(20))
            db.split_assignment(a, new, pair["student_id"], moved)
            for sid in moved:
                _remove_audio(old[sid])


def _drop_relaxed() -> None:
    """Úroveň „Volná“ skončila: její úkoly se hodnotí jako Začátečník, vypnuté části a vlastní meze zůstávají."""
    for a in db.assignments():
        if a["preset"] != "relaxed":
            continue
        a["preset"] = "beginner"
        db.update_assignment(a["id"], preset="beginner", thresholds=_current_thresholds({**a, "thresholds": {"custom": False, **a["thresholds"]}}))
        for s in db.submissions(a["id"]):
            if s["status"] == "done":
                db.set_status(s["id"], "queued")


def _migrate() -> None:
    """Jednorázové převody dat, číslo verze drží databáze."""
    if db.version() < 1:
        _own_assignments()
        db.set_version(1)
    if db.version() < 2:
        db.requeue_all()  # slovní popisy chyb a čistota hry
        db.set_version(2)
    if db.version() < 3:
        _drop_relaxed()
        db.set_version(3)
    if db.version() < 4:
        db.requeue_all()  # značka se jménem zahraného tónu
        db.set_version(4)
    if db.version() < 5:
        db.requeue_all()  # jedno zaváhání = jedna chyba, ticho místo noty = vynechaná
        db.set_version(5)
    if db.version() < 6:
        db.requeue_all()  # výsledek nese, co se kontrolovalo; změří se průběh tónu pro rychlé přepínání
        db.set_version(6)
    if db.version() < 7:
        db.requeue_all()  # rytmická chyba patří notě, která trvala jinak, ne té po ní
        db.set_version(7)


# ---------------------------------------------------------------------------
# Fronta analýz
# ---------------------------------------------------------------------------


def _run_analysis(musicxml: str, audio: str, tempo: float, thresholds: dict, backend: str, model: str) -> dict:
    """Běží v samostatném procesu (CPU, torch). Model zůstává načtený mezi úlohami."""
    from .audio import transcode_for_playback
    from .pipeline import analyze

    if is_pdf(musicxml):
        return _recording_only(audio)
    res = analyze(musicxml, audio, tempo_bpm=tempo, thresholds=thresholds, backend=backend, model=model, track_cache=track_path(audio))
    try:
        if not os.path.exists(playback_path(audio)):  # při novém hodnocení už je
            transcode_for_playback(audio, playback_path(audio))
    except Exception:  # noqa: BLE001 – přehrávání pak použije originál
        log.exception("převod pro přehrávání selhal")
    return res


def _recording_only(audio: str) -> dict:
    """Noty v PDF nejde s hrou porovnat: nahrávka se jen připraví k poslechu."""
    import time

    from .audio import decode, SR, transcode_for_playback

    t = time.perf_counter()
    try:
        transcode_for_playback(audio, playback_path(audio))
    except Exception:
        raise ValueError("Nahrávku se nepodařilo přečíst. Zkuste ji pořídit znovu.")
    duration = round(len(decode(playback_path(audio))) / SR, 2)
    return {"audio_only": True, "summary": {"text": "bez hodnocení"}, "audio": {"duration_s": duration}, "timings_s": {"total": round(time.perf_counter() - t, 3)}}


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


def track_path(audio_path: str) -> str:
    """Změřený průběh tónu vedle nahrávky."""
    return os.path.splitext(audio_path)[0] + ".track.npz"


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
    keep = {k: th[k] for k in ("skip", "custom", "levels") if k in th}
    if th["custom"]:
        keep.update(cents_ok=th["cents_ok"], cents_err=th["cents_err"])
    return {**mixed_preset(a["preset"], th.get("levels") or {}), **keep}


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
    """Adresy stránek neposílat v Refereru a neindexovat."""
    resp = await call_next(request)
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Robots-Tag"] = "noindex"
    return resp


# ---------------------------------------------------------------------------
# Přihlášení
# ---------------------------------------------------------------------------

brake = auth.LoginBrake()


def _session_hash(request: Request) -> str:
    return auth.token_hash(request.cookies.get(SESSION_COOKIE, ""))


def _user(request: Request) -> dict:
    acc = db.session_account(_session_hash(request))
    if acc is None:
        raise HTTPException(401, "Přihlaste se.")
    return acc


def _teacher(user: dict = Depends(_user)) -> dict:
    if user["role"] != "teacher":
        raise HTTPException(403, "Tohle může jen učitel.")
    return user


def _me(acc: dict) -> dict:
    st = db.student_by("id", acc["student_id"]) if acc["student_id"] else None
    return {"username": acc["username"], "role": acc["role"], "name": st["name"] if st else None, "default_password": bool(acc["is_default"])}


@app.post("/api/login")
def login(request: Request, response: Response, username: str = Form(...), password: str = Form(...)):
    ip = request.client.host if request.client else ""
    if brake.blocked(ip):
        raise HTTPException(429, "Moc špatných pokusů. Zkuste to za pár minut.")
    acc = db.account_by("username", auth.username_from(username))
    # u neznámého jména se heslo ověřuje taky, ať se z doby odpovědi nepozná, které účty existují
    if not auth.check_password(password.strip(), acc["password"] if acc else _DUMMY_HASH) or acc is None:
        brake.failed(ip)
        raise HTTPException(401, "Špatné jméno nebo heslo.")
    brake.ok(ip)
    token = secrets.token_urlsafe(32)
    expires = (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds")
    db.create_session(auth.token_hash(token), acc["id"], expires)
    response.set_cookie(SESSION_COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=request.url.scheme == "https")
    return _me(acc)


_DUMMY_HASH = auth.hash_password(secrets.token_hex(8))


@app.post("/api/logout")
def logout(request: Request, response: Response):
    db.delete_session(_session_hash(request))
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: dict = Depends(_user)):
    return _me(user)


@app.post("/api/me/password")
def change_password(request: Request, old: str = Form(...), new: str = Form(...), user: dict = Depends(_user)):
    if not auth.check_password(old.strip(), user["password"]):
        raise HTTPException(400, "Současné heslo nesedí.")
    new = new.strip()
    if len(new) < MIN_PASSWORD:
        raise HTTPException(400, f"Nové heslo musí mít aspoň {MIN_PASSWORD} znaků.")
    db.set_password(user["id"], auth.hash_password(new), keep_session=_session_hash(request))
    return {"ok": True}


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


def _sample_path(a: dict) -> str | None:
    """Ukázka patří ke skladbě, ze které úkol vznikl."""
    p = db.piece(a["piece_id"])
    return p["sample_path"] if p else None


def _public(a: dict) -> dict:
    return {
        "title": a["title"],
        "tempo_bpm": a["tempo_bpm"],
        "beats_per_measure": a["beats_per_measure"],
        "preset": a["preset"],
        "thresholds": a["thresholds"],
        "n_notes": a["n_notes"],
        "goal": a["goal"],
        "ended_at": a["ended_at"],
        "note": a["note"],
        "has_sample": bool(_sample_path(a)),
        "pages": page_count(a["musicxml_path"]) if is_pdf(a["musicxml_path"]) else 0,
    }


# ---------------------------------------------------------------------------
# Skladby
# ---------------------------------------------------------------------------


def _pieces() -> dict:
    mine = [{**{k: p[k] for k in ("id", "title", "tempo_bpm")}, "has_sample": bool(p["sample_path"]), "pdf": is_pdf(p["musicxml_path"])} for p in db.pieces()]
    return {"mine": mine, "library": list(LIBRARY.values())}


def _piece(pid: str) -> dict:
    """Skladba učitele, nebo z obecné knihovny."""
    if pid in LIBRARY:
        return {**LIBRARY[pid], "musicxml_path": os.path.join(LIBRARY_DIR, pid + ".musicxml"), "sample_path": None}
    p = db.piece(pid)
    if p is None:
        raise HTTPException(404, "Skladba neexistuje.")
    return p


def _my_piece(pid: str) -> dict:
    p = _piece(pid)
    if pid in LIBRARY:
        raise HTTPException(400, "Skladby z obecné knihovny nejde měnit.")
    return p


@app.get("/api/pieces", dependencies=[Depends(_teacher)])
def pieces():
    return _pieces()


@app.post("/api/pieces", dependencies=[Depends(_teacher)])
async def create_piece(title: str = Form(...), musicxml: UploadFile = File(...), sample: UploadFile | None = File(None)):
    title = title.strip()[:200]
    if not title:
        raise HTTPException(400, "Chybí název skladby.")
    raw = await musicxml.read(MAX_SCORE_BYTES + 1)
    if len(raw) > MAX_SCORE_BYTES:
        raise HTTPException(413, "Soubor s notami je příliš velký.")
    pdf = b"%PDF-" in raw[:1024]
    try:
        content = raw if pdf else _read_score_upload(musicxml.filename or "", raw)
    except Exception:
        raise HTTPException(400, "Soubor .mxl se nepodařilo rozbalit.")
    pid = uuid.uuid4().hex
    pdir = os.path.join(DATA_DIR, "pieces", pid)
    os.makedirs(pdir, exist_ok=True)
    path = os.path.join(pdir, "score.pdf" if pdf else "score.musicxml")
    try:
        with open(path, "wb") as f:
            f.write(content)
        if pdf:
            await asyncio.to_thread(_render_pdf, path)
        info = await asyncio.to_thread(_score_info, path, None)
        sample_path = await _store_sample(pdir, sample) if sample is not None and sample.filename else None
    except HTTPException:
        _rmtree(pdir)
        raise
    db.create_piece(pid, title, path, info["tempo_bpm"], sample_path)
    return {"id": pid}


def _render_pdf(path: str) -> None:
    try:
        render_pdf(path)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/pieces/{pid}", dependencies=[Depends(_teacher)])
def piece(pid: str):
    p = _piece(pid)
    return {"id": pid, "title": p["title"], "composer": p.get("composer"), "tempo_bpm": p["tempo_bpm"], "has_sample": bool(p["sample_path"]), "mine": pid not in LIBRARY, "pages": page_count(p["musicxml_path"]) if is_pdf(p["musicxml_path"]) else 0}


@app.get("/api/pieces/{pid}/score", dependencies=[Depends(_teacher)])
def piece_score(pid: str):
    return FileResponse(_piece(pid)["musicxml_path"], media_type="application/vnd.recordare.musicxml+xml")


@app.get("/api/pieces/{pid}/pages/{n}", dependencies=[Depends(_teacher)])
def piece_page(pid: str, n: int):
    return _page_response(_piece(pid)["musicxml_path"], n)


def _page_response(score: str, n: int) -> FileResponse:
    if not is_pdf(score) or not os.path.exists(page_path(score, n)):
        raise HTTPException(404, "Stránka neexistuje.")
    return FileResponse(page_path(score, n), media_type="image/png")


@app.get("/api/pieces/{pid}/sample", dependencies=[Depends(_teacher)])
def piece_sample(pid: str):
    return _sample_response(_piece(pid)["sample_path"])


@app.post("/api/pieces/{pid}/sample", dependencies=[Depends(_teacher)])
async def set_sample(pid: str, audio: UploadFile = File(...)):
    p = _my_piece(pid)
    db.set_sample(pid, await _store_sample(os.path.dirname(p["musicxml_path"]), audio))
    if p["sample_path"]:
        _remove_audio(p["sample_path"])
    return {"ok": True}


@app.delete("/api/pieces/{pid}/sample", dependencies=[Depends(_teacher)])
def delete_sample(pid: str):
    p = _my_piece(pid)
    db.set_sample(pid, None)
    if p["sample_path"]:
        _remove_audio(p["sample_path"])
    return {"ok": True}


@app.delete("/api/pieces/{pid}", dependencies=[Depends(_teacher)])
def delete_piece(pid: str):
    p = _my_piece(pid)
    db.delete_piece(pid)
    _rmtree(os.path.dirname(p["musicxml_path"]))
    return {"ok": True}


def _sample_response(path: str | None) -> FileResponse:
    if not path or not os.path.exists(path):
        raise HTTPException(404, "Skladba nemá ukázku.")
    return FileResponse(path, media_type="audio/mp4")


@app.get("/api/presets")
def presets():
    return PRESETS


def _plan(goal: int, note: str) -> dict:
    """Zadání pro žáka: kolikrát skladbu zahrát do příští hodiny a vzkaz."""
    if not 0 <= goal <= 50:
        raise HTTPException(400, "Kolikrát zahrát musí být 0 až 50.")
    return {"goal": goal or None, "note": note.strip()[:1000]}


async def _store_sample(folder: str, audio: UploadFile) -> str:
    """Ukázku od učitele převede do formátu, který přehraje každý mobil, a vrátí cestu."""
    from .audio import transcode_for_playback

    raw = os.path.join(folder, f"sample-{uuid.uuid4().hex}")
    dst = raw + ".m4a"
    try:
        await _save_upload(audio, raw)
        await asyncio.to_thread(transcode_for_playback, raw, dst)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(400, "Ukázku se nepodařilo přečíst jako zvuk.")
    finally:
        _remove_audio(raw)
    return dst


def _tempo(tempo_bpm: float | None) -> float | None:
    if tempo_bpm is not None and not 20 <= tempo_bpm <= 300:
        raise HTTPException(400, "Tempo musí být mezi 20 a 300.")
    return tempo_bpm


def _thresholds(preset: str, cents_ok: float | None = None, cents_err: float | None = None, skip: list[str] | None = None, levels: dict[str, str | None] | None = None) -> dict:
    """Prahy hodnocení z úrovně (i zvlášť pro jednotlivé kontroly), vlastních mezí intonace a vypnutých kontrol."""
    levels = {k: v for k, v in (levels or {}).items() if v and v != preset}
    if not {preset, *levels.values()} <= set(PRESETS):
        raise HTTPException(400, "Neznámá úroveň hodnocení.")
    th = {**mixed_preset(preset, levels), "levels": levels, "skip": [c for c in CHECKS if c in (skip or [])], "custom": cents_ok is not None or cents_err is not None}
    if len(th["skip"]) == len(CHECKS):
        raise HTTPException(400, "Vyberte aspoň jednu věc, která se má hodnotit.")
    if cents_ok is not None:
        th["cents_ok"] = float(cents_ok)
    if cents_err is not None:
        th["cents_err"] = float(cents_err)
    if th["cents_err"] < th["cents_ok"]:
        raise HTTPException(400, "Práh chyby musí být větší než práh „v pořádku“.")
    return th


def _levels(level_pitch: str | None = Form(None), level_rhythm: str | None = Form(None), level_tempo: str | None = Form(None)) -> dict:
    """Přísnost jednotlivých kontrol, když se liší od celkové."""
    return dict(zip(LEVEL_KEYS, (level_pitch, level_rhythm, level_tempo)))


def _skip_from(checks: list[str]) -> list[str]:
    """Vybrané kontroly -> vypnuté."""
    if not set(checks) & set(CHECKS):
        raise HTTPException(400, "Vyberte aspoň jednu věc, která se má kontrolovat.")
    return [c for c in CHECKS if c not in checks]


def _score_info(path: str, tempo_bpm: float | None) -> dict:
    if is_pdf(path):
        return dict(tempo_bpm=tempo_bpm or 0, beats_per_measure=0, n_notes=0)  # tempo 0 = neurčené
    from .score import load_score

    try:
        sc = load_score(path, tempo_bpm)
    except Exception:
        raise HTTPException(400, "Soubor se nepodařilo přečíst jako MusicXML.")
    if not sc.notes:
        raise HTTPException(400, "V notách nejsou žádné noty.")
    durs = Counter(round(m["dur_q"], 3) for m in sc.measures)
    return dict(
        tempo_bpm=round(sc.tempo_qpm / sc.beat_q, 2),
        beats_per_measure=durs.most_common(1)[0][0] / sc.beat_q if durs else 4,
        n_notes=len(sc.notes),
    )


def _store_assignment(student_id: str, title: str, score: str, tempo_bpm: float | None, preset: str, th: dict, **extra) -> str:
    """Založí žákovi úkol s vlastní kopií not, vrací jeho id."""
    info = _score_info(score, tempo_bpm)
    aid = uuid.uuid4().hex
    adir = os.path.join(DATA_DIR, "assignments", aid)
    os.makedirs(os.path.join(adir, "submissions"), exist_ok=True)
    path = os.path.join(adir, "score.pdf" if is_pdf(score) else "score.musicxml")
    shutil.copyfile(score, path)
    if is_pdf(score):
        for n in range(1, page_count(score) + 1):
            shutil.copyfile(page_path(score, n), page_path(path, n))
    tokens = dict(student_token=secrets.token_urlsafe(16), teacher_token=secrets.token_urlsafe(20))
    db.create_assignment(id=aid, title=title, musicxml_path=path, preset=preset, thresholds=th, **info, **tokens, **extra)
    db.assign(aid, student_id, secrets.token_urlsafe(16))
    return aid


def _assignment(role: str, token: str, user: dict = Depends(_user)) -> dict:
    """Úkol podle odkazu. Žák se dostane jen ke svému zadání, učitel ke všem."""
    if role == "teacher" and user["role"] == "teacher":
        if a := db.assignment_by("teacher_token", token):
            return a
    elif role == "student" and (pair := db.assigned("token", token)):
        if user["role"] == "teacher" or pair[0]["student_id"] == user["student_id"]:
            return {**db.assignment_by("id", pair[0]["assignment_id"]), "student": pair[0]}
    raise HTTPException(404, "Úkol neexistuje.")


def _student_task(token: str, user: dict = Depends(_user)) -> dict:
    return _assignment("student", token, user)


def _teacher_task(token: str, user: dict = Depends(_teacher)) -> dict:
    return _assignment("teacher", token, user)


@app.get("/api/student/{token}")
def student_assignment(a: dict = Depends(_student_task)):
    p = a["student"]
    return {
        **_public(a),
        "student": {"id": p["student_id"], "name": p["student_name"]},
        "checks": [c for c in CHECKS if c not in (json.loads(p["skip"]) if p["skip"] else a["thresholds"].get("skip") or [])],
        "played": db.played(p["student_id"]).get(a["id"], 0),
        "badges": _badges(p["student_id"]),
        "submissions": [{k: v for k, v in s.items() if k != "audio_path"} for s in db.submissions(a["id"]) if s["student_id"] == p["student_id"]],
    }


def _badges(student_id: str) -> dict:
    """Odznaky žáka; nově dosažené stupně rovnou uloží."""
    plays = [s for s in db.submission_list(student_id=student_id, limit=100000) if s["status"] == "done" and not s["mismatch"]]
    values, streak = badges.counts(plays, db.lessons(student_id))
    items = badges.overview(values, db.earned(student_id))
    db.save_badges(student_id, {b["key"]: b["level"] for b in items if b["level"]})
    return {"streak": streak, "items": items}


@app.get("/api/home")
def pupil_home(user: dict = Depends(_user)):
    """Domovská stránka žáka: všechny jeho úkoly."""
    if not user["student_id"]:
        raise HTTPException(403, "Tohle je stránka žáka.")
    st = db.student_by("id", user["student_id"])
    played = db.played(st["id"])
    keys = ("token", "title", "tempo_bpm", "n_submissions", "last_submission_at", "goal", "ended_at", "new_comments")
    last = db.lessons(st["id"])[:1]
    return {
        "name": st["name"],
        "badges": _badges(st["id"]),
        "lesson": {k: last[0][k] for k in ("held_at", "next_date", "note")} if last else None,
        "assignments": [{**{k: p[k] for k in keys}, "played": played.get(p["assignment_id"], 0)} for p in db.assigned("student_id", st["id"])],
    }


@app.get("/api/teacher/{token}")
def teacher_assignment(a: dict = Depends(_teacher_task)):
    pair = db.assigned("assignment_id", a["id"])
    return {
        **_public(a),
        "student": {"id": pair[0]["student_id"], "name": pair[0]["student_name"]} if pair else None,
        "played": db.played(pair[0]["student_id"]).get(a["id"], 0) if pair else 0,
        "history": [{"held_at": le["held_at"], **t} for le in db.lessons(pair[0]["student_id"]) for t in le["review"] if t["id"] == a["id"]] if pair else [],
        "submissions": [s for s in db.submission_list(student_id=pair[0]["student_id"] if pair else None) if s["assignment_id"] == a["id"]],
    }


@app.post("/api/teacher/{token}/settings")
async def assignment_settings(
    preset: str = Form(...),
    cents_ok: float | None = Form(None),
    cents_err: float | None = Form(None),
    skip: list[str] = Form([]),
    levels: dict = Depends(_levels),
    goal: int = Form(0),
    note: str = Form(""),
    tempo_bpm: float | None = Form(None),
    a: dict = Depends(_teacher_task),
):
    """Změní nastavení úkolu; když se změnila přísnost nebo tempo, znovu vyhodnotí jeho nahrávky."""
    th = _thresholds(preset, cents_ok, cents_err, skip, levels)
    tempo = _tempo(tempo_bpm) or a["tempo_bpm"]
    db.update_assignment(a["id"], preset=preset, thresholds=th, tempo_bpm=tempo, **_plan(goal, note))
    if is_pdf(a["musicxml_path"]):
        return {"requeued": 0}
    if set(th["skip"]) != set(a["thresholds"].get("skip") or []):
        for p in db.assigned("assignment_id", a["id"]):
            db.set_student_skip(a["id"], p["student_id"], None)  # žák zase začíná podle učitele
    if tempo == a["tempo_bpm"] and preset == a["preset"] and th == _current_thresholds(a):
        return {"requeued": 0}
    subs = db.submissions(a["id"])
    for s in subs:
        db.set_status(s["id"], "queued")
        worker.submit(s["id"])
    return {"requeued": len(subs)}


@app.post("/api/teacher/{token}/ended")
def end_assignment(on: bool = Form(...), a: dict = Depends(_teacher_task)):
    """Ukončí úkol mimo hodinu, nebo ho vrátí mezi platné."""
    db.update_assignment(a["id"], ended_at=now() if on else None)
    return {"ok": True}


@app.delete("/api/teacher/{token}")
def delete_assignment(a: dict = Depends(_teacher_task)):
    _delete_assignment(a)
    return {"ok": True}


def _delete_assignment(a: dict) -> None:
    db.delete_assignment(a["id"])
    _rmtree(os.path.dirname(a["musicxml_path"]))


@app.get("/api/{role}/{token}/sample")
def sample_file(a: dict = Depends(_assignment)):
    return _sample_response(_sample_path(a))


@app.get("/api/{role}/{token}/pages/{n}")
def score_page(n: int, a: dict = Depends(_assignment)):
    return _page_response(a["musicxml_path"], n)


@app.get("/api/{role}/{token}/score")
def score_file(a: dict = Depends(_assignment)):
    return FileResponse(a["musicxml_path"], media_type="application/vnd.recordare.musicxml+xml")


# ---------------------------------------------------------------------------
# Nahrávky
# ---------------------------------------------------------------------------


@app.post("/api/student/{token}/submissions")
async def upload(audio: UploadFile = File(...), a: dict = Depends(_student_task)):
    ext = os.path.splitext(audio.filename or "")[1].lower()
    if ext not in AUDIO_EXT:
        ct = (audio.content_type or "").split(";")[0]
        ext = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/wav": ".wav", "audio/x-wav": ".wav", "audio/mpeg": ".mp3"}.get(ct, ".webm")
    sid = uuid.uuid4().hex
    sdir = os.path.join(DATA_DIR, "assignments", a["id"], "submissions")
    os.makedirs(sdir, exist_ok=True)
    path = os.path.join(sdir, sid + ext)
    await _save_upload(audio, path)
    db.create_submission(sid, a["id"], path, a["student"]["student_id"])
    worker.submit(sid)
    return {"id": sid, "status": "queued"}


async def _save_upload(audio: UploadFile, path: str) -> None:
    size = 0
    with open(path, "wb") as f:
        while chunk := await audio.read(1 << 20):
            size += len(chunk)
            if size > MAX_AUDIO_BYTES:
                break
            f.write(chunk)
    if size > MAX_AUDIO_BYTES:
        os.remove(path)
        raise HTTPException(413, "Nahrávka je příliš dlouhá.")
    if size < 1000:
        os.remove(path)
        raise HTTPException(400, "Nahrávka je prázdná.")


def _submission(a: dict, sid: str) -> dict:
    """Nahrávka úkolu; v zadání jednoho žáka jen ta jeho."""
    s = db.submission(sid, a["id"])
    if s is None or (a.get("student") and s["student_id"] != a["student"]["student_id"]):
        raise HTTPException(404, "Nahrávka neexistuje.")
    return s


def _sub_public(s: dict) -> dict:
    out = {k: s[k] for k in ("id", "created_at", "status", "error", "summary", "duration_s", "comment", "starred")}
    out["result"] = s.get("result")
    if s["status"] in ("queued", "processing"):
        out["queue_position"] = worker.queue.qsize()
    return out


@app.get("/api/{role}/{token}/submissions/{sid}")
def submission(sid: str, a: dict = Depends(_assignment)):
    return _sub_public(_submission(a, sid))


@app.get("/api/student/{token}/submissions/{sid}/view")
async def filtered_submission(sid: str, checks: list[str] = Query([]), a: dict = Depends(_student_task)):
    """Hotová nahrávka tak, jak ji chce vidět žák: jen s vybranými kontrolami. Uložený výsledek (pro učitele) se nemění."""
    s = _submission(a, sid)
    out = _sub_public(s)
    if s["status"] != "done" or not s["result"] or s["result"].get("audio_only"):
        return out
    skip = _skip_from(checks)
    if [c for c in CHECKS if c not in skip] != s["result"].get("checks"):
        th = {**_current_thresholds(a), "skip": skip}
        out["result"] = await asyncio.get_running_loop().run_in_executor(worker.pool, _run_analysis, a["musicxml_path"], s["audio_path"], a["tempo_bpm"], th, PITCH_BACKEND, CREPE_MODEL)
    return out


@app.post("/api/student/{token}/checks")
def student_checks(checks: list[str] = Form([]), a: dict = Depends(_student_task)):
    """Zapamatuje, co chce žák vidět; bez výběru zase podle učitele."""
    db.set_student_skip(a["id"], a["student"]["student_id"], _skip_from(checks) if checks else None)
    return {"ok": True}


@app.post("/api/student/{token}/submissions/{sid}/seen")
def comment_seen(sid: str, a: dict = Depends(_student_task), user: dict = Depends(_user)):
    """Žák si přečetl komentář (když se dívá učitel, zůstane nepřečtený)."""
    if user["role"] == "student":
        db.comment_seen(_submission(a, sid)["id"])
    return {"ok": True}


@app.post("/api/student/{token}/submissions/{sid}/star")
def star(sid: str, on: bool = Form(...), a: dict = Depends(_student_task)):
    """Žák vybere nejlepší nahrávku ke kontrole; na úkol je jen jedna."""
    s = _submission(a, sid)
    if on:
        db.set_teacher_seen(s["id"], False)  # vybraná nahrávka je pro učitele zase nová
    db.set_star(s["id"], a["id"], a["student"]["student_id"], on)
    return {"ok": True}


@app.post("/api/teacher/{token}/submissions/{sid}/viewed")
def teacher_viewed(sid: str, on: bool = Form(...), a: dict = Depends(_teacher_task)):
    db.set_teacher_seen(_submission(a, sid)["id"], on)
    return {"ok": True}


@app.post("/api/teacher/{token}/submissions/{sid}/comment")
def comment(sid: str, text: str = Form(""), a: dict = Depends(_teacher_task)):
    s = _submission(a, sid)
    db.set_comment(s["id"], text.strip()[:2000] or None)
    return {"ok": True}


@app.get("/api/{role}/{token}/submissions/{sid}/audio")
def submission_audio(sid: str, a: dict = Depends(_assignment)):
    s = _submission(a, sid)
    if not os.path.exists(s["audio_path"]):
        raise HTTPException(404)
    play = playback_path(s["audio_path"])
    if os.path.exists(play):
        return FileResponse(play, media_type="audio/mp4")
    ext = os.path.splitext(s["audio_path"])[1]
    media = {".webm": "audio/webm", ".ogg": "audio/ogg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".wav": "audio/wav", ".mp3": "audio/mpeg"}.get(ext, "application/octet-stream")
    return FileResponse(s["audio_path"], media_type=media)


@app.delete("/api/teacher/{token}/submissions/{sid}")
def delete_submission(sid: str, a: dict = Depends(_teacher_task)):
    s = _submission(a, sid)
    _remove_audio(s["audio_path"])
    db.delete_submission(sid)
    return {"ok": True}


def _remove_audio(path: str) -> None:
    for p in (path, playback_path(path), track_path(path)):
        try:
            os.remove(p)
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# Přehled učitele
# ---------------------------------------------------------------------------


def _student_public(s: dict) -> dict:
    return {k: v for k, v in s.items() if k != "token"}


def _issue_login(student: dict) -> dict:
    """Založí žákovi účet, nebo mu dá nové heslo. Heslo se vrací jen teď, uložený je jen otisk."""
    password = auth.new_password()
    acc = db.account_by("student_id", student["id"])
    if acc:
        db.set_password(acc["id"], auth.hash_password(password))
        return {"username": acc["username"], "password": password}
    base = auth.username_from(student["name"]) or "zak"
    username, n = base, 2
    while db.account_by("username", username):
        username, n = f"{base}{n}", n + 1
    db.create_account(uuid.uuid4().hex, username, auth.hash_password(password), "student", student["id"])
    return {"username": username, "password": password}


@app.post("/api/admin/students", dependencies=[Depends(_teacher)])
def admin_create_student(name: str = Form(...)):
    name = " ".join(name.split())[:100]
    if not name:
        raise HTTPException(400, "Chybí jméno žáka.")
    if db.student_by("name", name):
        raise HTTPException(400, "Žák s tímto jménem už existuje.")
    st = db.student_by("id", _new_student(name))
    return {"id": st["id"], "login": _issue_login(st)}


@app.post("/api/admin/students/{sid}/login", dependencies=[Depends(_teacher)])
def admin_new_login(sid: str):
    return _issue_login(_student(sid))


def _student(sid: str) -> dict:
    s = db.student_by("id", sid)
    if s is None:
        raise HTTPException(404, "Žák neexistuje.")
    return s


@app.get("/api/admin/students/{sid}", dependencies=[Depends(_teacher)])
def admin_student(sid: str):
    s = _student(sid)
    acc = db.account_by("student_id", sid)
    played = db.played(sid)
    mine = db.assigned("student_id", sid)
    return {
        "student": {**_student_public(s), "username": acc["username"] if acc else None},
        "assignments": [
            {**{k: p[k] for k in ("title", "tempo_bpm", "preset", "goal", "note", "ended_at", "teacher_token", "n_submissions", "last_submission_at")}, "played": played.get(p["assignment_id"], 0), "pages": int(is_pdf(p["musicxml_path"])), "thresholds": json.loads(p["thresholds"])} for p in mine
        ],
        "lessons": db.lessons(sid),
        "badges": _badges(sid),
        "pieces": _pieces(),
        "submissions": db.submission_list(student_id=sid),
    }


@app.post("/api/admin/students/{sid}/assignments", dependencies=[Depends(_teacher)])
def create_assignment(
    sid: str,
    piece: str = Form(...),
    tempo_bpm: float | None = Form(None),
    preset: str = Form("beginner"),
    cents_ok: float | None = Form(None),
    cents_err: float | None = Form(None),
    skip: list[str] = Form([]),
    levels: dict = Depends(_levels),
    goal: int = Form(0),
    note: str = Form(""),
):
    """Zadá skladbu jednomu žákovi."""
    _student(sid)
    p = _piece(piece)
    th = _thresholds(preset, cents_ok, cents_err, skip, levels)
    aid = _store_assignment(sid, p["title"], p["musicxml_path"], _tempo(tempo_bpm), preset, th, **_plan(goal, note), piece_id=None if piece in LIBRARY else piece)
    return {"teacher_token": db.assignment_by("id", aid)["teacher_token"]}


class LessonTask(BaseModel):
    token: str
    keep: bool
    goal: int = 0
    note: str = ""


class LessonIn(BaseModel):
    note: str = Field("", max_length=5000)
    private_note: str = Field("", max_length=5000)
    next_date: date | None = None
    tasks: list[LessonTask] = []


@app.post("/api/admin/students/{sid}/lessons", dependencies=[Depends(_teacher)])
def create_lesson(sid: str, body: LessonIn):
    """Zapíše hodinu: poznámky, jak dopadly úkoly od minula, co platí dál a co končí. Počítání začíná znovu."""
    _student(sid)
    played = db.played(sid)
    active = {p["teacher_token"]: p for p in db.assigned("student_id", sid) if not p["ended_at"]}
    review, changes = [], {}
    for t in body.tasks:
        if (p := active.get(t.token)) is None:
            continue  # mezitím smazaný nebo ukončený
        plan = _plan(t.goal, t.note)
        aid = p["assignment_id"]
        review.append({"id": aid, "title": p["title"], "goal": p["goal"], "played": played.get(aid, 0), "keep": t.keep, "next_goal": plan["goal"] if t.keep else None})
        changes[aid] = {"keep": t.keep, "goal": plan["goal"], "note": plan["note"]} if t.keep else {"keep": False, "goal": p["goal"], "note": p["note"]}
    db.save_lesson({"id": uuid.uuid4().hex, "student_id": sid, "review": review, **_lesson_fields(body)}, changes)
    return {"ok": True}


def _lesson_fields(body: LessonIn) -> dict:
    return {"note": body.note.strip(), "private_note": body.private_note.strip(), "next_date": body.next_date.isoformat() if body.next_date else None}


@app.post("/api/admin/lessons/{lid}", dependencies=[Depends(_teacher)])
def edit_lesson(lid: str, body: LessonIn):
    if not db.update_lesson(lid, **_lesson_fields(body)):
        raise HTTPException(404, "Hodina neexistuje.")
    return {"ok": True}


@app.delete("/api/admin/lessons/{lid}", dependencies=[Depends(_teacher)])
def delete_lesson(lid: str):
    db.delete_lesson(lid)
    return {"ok": True}


@app.delete("/api/admin/students/{sid}", dependencies=[Depends(_teacher)])
def admin_delete_student(sid: str):
    _student(sid)
    for p in db.assigned("student_id", sid):
        _delete_assignment(db.assignment_by("id", p["assignment_id"]))
    for path in db.delete_student(sid):
        _remove_audio(path)
    return {"ok": True}


@app.get("/api/admin/overview", dependencies=[Depends(_teacher)])
def admin_overview():
    students = []
    for s in db.students():
        played = db.played(s["id"])
        goals = [{"goal": p["goal"], "played": played.get(p["assignment_id"], 0)} for p in db.assigned("student_id", s["id"]) if not p["ended_at"]]
        last = db.lessons(s["id"])[:1]
        students.append({**_student_public(s), "goals": goals, "next_date": last[0]["next_date"] if last else None})
    return {"recent": db.submission_list(limit=RECENT), "students": students, "pieces": _pieces()}


@app.post("/api/admin/demo", dependencies=[Depends(_teacher)])
async def admin_demo():
    """Založí ukázkový úkol a žáka se syntetickými nahrávkami (data nahrání jsou smyšlená)."""
    for name, files in DEMO.items():
        st = db.student_by("name", name)
        student_id = st["id"] if st else _new_student(name)
        aid = await asyncio.to_thread(_store_assignment, student_id, "Ukázka: Valčík a moll", os.path.join(DEMO_DIR, "valcik.musicxml"), None, "beginner", _thresholds("beginner"))
        sdir = os.path.join(DATA_DIR, "assignments", aid, "submissions")
        for file, days_ago in files:
            sid = uuid.uuid4().hex
            path = os.path.join(sdir, sid + ".m4a")
            shutil.copyfile(os.path.join(DEMO_DIR, file), path)
            when = (datetime.now(timezone.utc) - timedelta(days=days_ago)).isoformat(timespec="seconds")
            db.create_submission(sid, aid, path, student_id, when)
            worker.submit(sid)
    return {"ok": True}


_seed_accounts()
_migrate()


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


