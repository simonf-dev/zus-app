"""SQLite úložiště: úkoly a nahrávky. Soubory leží na disku v DATA_DIR."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS assignment (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    musicxml_path TEXT NOT NULL,
    tempo_bpm REAL NOT NULL,
    beats_per_measure REAL,
    preset TEXT NOT NULL,
    thresholds TEXT NOT NULL,
    student_token TEXT NOT NULL UNIQUE,
    teacher_token TEXT NOT NULL UNIQUE,
    n_notes INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS submission (
    id TEXT PRIMARY KEY,
    assignment_id TEXT NOT NULL REFERENCES assignment(id) ON DELETE CASCADE,
    audio_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,          -- queued | processing | done | failed
    error TEXT,
    result TEXT,                   -- JSON
    summary TEXT,
    duration_s REAL
);
CREATE TABLE IF NOT EXISTS student (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token TEXT NOT NULL UNIQUE,     -- osobní stránka žáka se všemi úkoly
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assignment_student (
    assignment_id TEXT NOT NULL REFERENCES assignment(id) ON DELETE CASCADE,
    student_id TEXT NOT NULL REFERENCES student(id) ON DELETE CASCADE,
    token TEXT NOT NULL UNIQUE,     -- odkaz jednoho žáka na jeden úkol
    PRIMARY KEY (assignment_id, student_id)
);
CREATE INDEX IF NOT EXISTS submission_assignment ON submission(assignment_id, created_at);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        self.path = path
        with self.conn() as c:
            c.executescript(SCHEMA)
            if "student_id" not in [r["name"] for r in c.execute("PRAGMA table_info(submission)")]:
                # starší databáze: nahrávky bez žáka zůstanou s NULL
                c.execute("ALTER TABLE submission ADD COLUMN student_id TEXT REFERENCES student(id) ON DELETE CASCADE")
            c.execute("CREATE INDEX IF NOT EXISTS submission_student ON submission(student_id, created_at)")

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA journal_mode = WAL")
            self._local.c = c
        return c

    # --- úkoly -------------------------------------------------------------
    def create_assignment(self, **a) -> None:
        a = {**a, "thresholds": json.dumps(a["thresholds"]), "created_at": now()}
        cols = ",".join(a)
        with self.conn() as c:
            c.execute(f"INSERT INTO assignment ({cols}) VALUES ({','.join('?' * len(a))})", tuple(a.values()))

    def assignment_by(self, field: str, token: str) -> dict | None:
        assert field in ("student_token", "teacher_token", "id")
        r = self.conn().execute(f"SELECT * FROM assignment WHERE {field} = ?", (token,)).fetchone()
        if r is None:
            return None
        d = dict(r)
        d["thresholds"] = json.loads(d["thresholds"])
        return d

    def assignments(self) -> list[dict]:
        rows = self.conn().execute(
            """SELECT a.*, COUNT(s.id) AS n_submissions, MAX(s.created_at) AS last_submission_at
               FROM assignment a LEFT JOIN submission s ON s.assignment_id = a.id
               GROUP BY a.id ORDER BY COALESCE(MAX(s.created_at), a.created_at) DESC"""
        ).fetchall()
        return [{**dict(r), "thresholds": json.loads(r["thresholds"])} for r in rows]

    def set_assignment_rating(self, id: str, preset: str, thresholds: dict) -> None:
        with self.conn() as c:
            c.execute("UPDATE assignment SET preset = ?, thresholds = ? WHERE id = ?", (preset, json.dumps(thresholds), id))

    def delete_assignment(self, id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM assignment WHERE id = ?", (id,))  # nahrávky smaže ON DELETE CASCADE

    def stats(self) -> dict:
        week = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        r = self.conn().execute(
            """SELECT (SELECT COUNT(*) FROM assignment) AS assignments,
                      COUNT(*) AS submissions,
                      COALESCE(SUM(created_at >= ?), 0) AS week,
                      COALESCE(SUM(status IN ('queued','processing')), 0) AS pending,
                      COALESCE(SUM(status = 'failed'), 0) AS failed
               FROM submission""",
            (week,),
        ).fetchone()
        return dict(r)

    def submission_list(self, student_id: str | None = None, limit: int = 500) -> list[dict]:
        """Nahrávky napříč úkoly (nebo jednoho žáka) od nejnovější, bez podrobného výsledku."""
        rows = self.conn().execute(
            """SELECT s.id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id,
                      st.name AS student_name, a.id AS assignment_id, a.title, a.teacher_token,
                      json_extract(s.result, '$.summary.measures_to_fix') AS measures_to_fix,
                      json_extract(s.result, '$.summary.measures_warn') AS measures_warn,
                      json_extract(s.result, '$.tempo.played_bpm') AS played_bpm,
                      json_extract(s.result, '$.mismatch') AS mismatch
               FROM submission s JOIN assignment a ON a.id = s.assignment_id LEFT JOIN student st ON st.id = s.student_id
               WHERE ?1 IS NULL OR s.student_id = ?1
               ORDER BY s.created_at DESC LIMIT ?2""",
            (student_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- žáci --------------------------------------------------------------
    def create_student(self, id: str, name: str, token: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO student (id, name, token, created_at) VALUES (?,?,?,?)", (id, name, token, now()))

    def students(self) -> list[dict]:
        rows = self.conn().execute(
            """SELECT st.*, COUNT(s.id) AS n_submissions, SUM(s.duration_s) AS total_s, MAX(s.created_at) AS last_submission_at
               FROM student st LEFT JOIN submission s ON s.student_id = st.id GROUP BY st.id ORDER BY st.name"""
        ).fetchall()
        return [dict(r) for r in rows]

    def student_by(self, field: str, value: str) -> dict | None:
        assert field in ("id", "token", "name")
        r = self.conn().execute(f"SELECT * FROM student WHERE {field} = ?", (value,)).fetchone()
        return dict(r) if r else None

    def delete_student(self, id: str) -> list[str]:
        """Smaže žáka i jeho nahrávky z DB, vrací cesty ke zvukovým souborům."""
        with self.conn() as c:
            paths = [r["audio_path"] for r in c.execute("SELECT audio_path FROM submission WHERE student_id = ?", (id,))]
            c.execute("DELETE FROM student WHERE id = ?", (id,))
        return paths

    def assign(self, assignment_id: str, student_id: str, token: str) -> None:
        with self.conn() as c:
            c.execute("INSERT OR IGNORE INTO assignment_student VALUES (?,?,?)", (assignment_id, student_id, token))

    def assigned(self, field: str, value: str) -> list[dict]:
        """Dvojice žák–úkol podle student_id, assignment_id nebo tokenu odkazu."""
        assert field in ("student_id", "assignment_id", "token")
        rows = self.conn().execute(
            f"""SELECT p.*, st.name AS student_name, st.token AS home_token, a.title, a.tempo_bpm, a.teacher_token,
                       (SELECT COUNT(*) FROM submission s WHERE s.assignment_id = p.assignment_id AND s.student_id = p.student_id) AS n_submissions,
                       (SELECT MAX(created_at) FROM submission s WHERE s.assignment_id = p.assignment_id AND s.student_id = p.student_id) AS last_submission_at
                FROM assignment_student p JOIN student st ON st.id = p.student_id JOIN assignment a ON a.id = p.assignment_id
                WHERE p.{field} = ? ORDER BY {"st.name" if field == "assignment_id" else "a.created_at DESC"}""",
            (value,),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- nahrávky ----------------------------------------------------------
    def create_submission(self, id: str, assignment_id: str, audio_path: str, student_id: str | None = None, created_at: str | None = None) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO submission (id, assignment_id, audio_path, created_at, status, student_id) VALUES (?,?,?,?, 'queued', ?)",
                (id, assignment_id, audio_path, created_at or now(), student_id),
            )

    def submission(self, id: str, assignment_id: str | None = None) -> dict | None:
        q = "SELECT * FROM submission WHERE id = ?"
        args: tuple = (id,)
        if assignment_id is not None:
            q += " AND assignment_id = ?"
            args = (id, assignment_id)
        r = self.conn().execute(q, args).fetchone()
        return _sub(r)

    def submissions(self, assignment_id: str) -> list[dict]:
        rows = self.conn().execute(
            """SELECT s.id, s.assignment_id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id, st.name AS student_name
               FROM submission s LEFT JOIN student st ON st.id = s.student_id WHERE s.assignment_id = ? ORDER BY s.created_at DESC""",
            (assignment_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def pending_submissions(self) -> list[str]:
        rows = self.conn().execute("SELECT id FROM submission WHERE status IN ('queued','processing') ORDER BY created_at").fetchall()
        return [r["id"] for r in rows]

    def set_status(self, id: str, status: str, error: str | None = None) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET status = ?, error = ? WHERE id = ?", (status, error, id))

    def set_result(self, id: str, result: dict) -> None:
        with self.conn() as c:
            c.execute(
                "UPDATE submission SET status = 'done', error = NULL, result = ?, summary = ?, duration_s = ? WHERE id = ?",
                (json.dumps(result, ensure_ascii=False), result["summary"]["text"], result.get("audio", {}).get("duration_s"), id),
            )

    def delete_submission(self, id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM submission WHERE id = ?", (id,))


def _sub(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    if d.get("result"):
        d["result"] = json.loads(d["result"])
    return d
