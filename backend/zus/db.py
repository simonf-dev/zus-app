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

    def recent_submissions(self, limit: int) -> list[dict]:
        rows = self.conn().execute(
            """SELECT s.id, s.created_at, s.status, s.error, s.summary, s.duration_s, a.title, a.teacher_token,
                      json_extract(s.result, '$.summary.measures_to_fix') AS measures_to_fix,
                      json_extract(s.result, '$.summary.measures_warn') AS measures_warn,
                      json_extract(s.result, '$.mismatch') AS mismatch
               FROM submission s JOIN assignment a ON a.id = s.assignment_id
               ORDER BY s.created_at DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- nahrávky ----------------------------------------------------------
    def create_submission(self, id: str, assignment_id: str, audio_path: str) -> None:
        with self.conn() as c:
            c.execute(
                "INSERT INTO submission (id, assignment_id, audio_path, created_at, status) VALUES (?,?,?,?, 'queued')",
                (id, assignment_id, audio_path, now()),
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
            "SELECT id, assignment_id, created_at, status, error, summary, duration_s FROM submission WHERE assignment_id = ? ORDER BY created_at DESC",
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
