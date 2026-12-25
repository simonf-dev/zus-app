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
CREATE TABLE IF NOT EXISTS account (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    password TEXT NOT NULL,         -- scrypt, viz auth.py
    role TEXT NOT NULL,             -- teacher | student
    student_id TEXT UNIQUE REFERENCES student(id) ON DELETE CASCADE,
    is_default INTEGER NOT NULL DEFAULT 0,  -- výchozí heslo, které je vidět v repozitáři
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS session (
    token_hash TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES account(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS submission_assignment ON submission(assignment_id, created_at);
"""


# sloupce přidané později: tabulka -> [(sloupec, typ)]
ADDED = {
    "submission": [
        ("student_id", "TEXT REFERENCES student(id) ON DELETE CASCADE"),  # starší nahrávky zůstanou bez žáka
        ("comment", "TEXT"),
        ("comment_seen", "INTEGER NOT NULL DEFAULT 1"),
        ("starred", "INTEGER NOT NULL DEFAULT 0"),  # žák ji vybral jako nejlepší, nejvýš jedna na úkol
    ],
    "assignment": [("per_week", "INTEGER"), ("note", "TEXT"), ("sample_path", "TEXT")],
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class DB:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        self.path = path
        with self.conn() as c:
            c.executescript(SCHEMA)
            for table, cols in ADDED.items():
                have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
                for name, decl in cols:
                    if name not in have:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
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

    # --- účty --------------------------------------------------------------
    def create_account(self, id: str, username: str, password: str, role: str, student_id: str | None = None, is_default: bool = False) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO account VALUES (?,?,?,?,?,?,?)", (id, username, password, role, student_id, int(is_default), now()))

    def account_by(self, field: str, value: str) -> dict | None:
        assert field in ("id", "username", "student_id", "role")
        r = self.conn().execute(f"SELECT * FROM account WHERE {field} = ?", (value,)).fetchone()
        return dict(r) if r else None

    def set_password(self, account_id: str, password: str, keep_session: str | None = None) -> None:
        """Nové heslo odhlásí všechna zařízení kromě toho, ze kterého se mění."""
        with self.conn() as c:
            c.execute("UPDATE account SET password = ?, is_default = 0 WHERE id = ?", (password, account_id))
            c.execute("DELETE FROM session WHERE account_id = ? AND token_hash IS NOT ?", (account_id, keep_session))

    def create_session(self, token_hash: str, account_id: str, expires_at: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM session WHERE expires_at < ?", (now(),))
            c.execute("INSERT INTO session VALUES (?,?,?)", (token_hash, account_id, expires_at))

    def session_account(self, token_hash: str) -> dict | None:
        r = self.conn().execute("SELECT a.* FROM session s JOIN account a ON a.id = s.account_id WHERE s.token_hash = ? AND s.expires_at >= ?", (token_hash, now())).fetchone()
        return dict(r) if r else None

    def delete_session(self, token_hash: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM session WHERE token_hash = ?", (token_hash,))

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

    def set_assignment_rating(self, id: str, preset: str, thresholds: dict, per_week: int | None, note: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE assignment SET preset = ?, thresholds = ?, per_week = ?, note = ? WHERE id = ?", (preset, json.dumps(thresholds), per_week, note, id))

    def set_sample(self, id: str, path: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE assignment SET sample_path = ? WHERE id = ?", (path, id))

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

    def submission_list(self, student_id: str | None = None, limit: int = 500, to_check: bool = False) -> list[dict]:
        """Nahrávky napříč úkoly (nebo jednoho žáka) od nejnovější, bez podrobného výsledku.

        `to_check`: jen ty, které žák vybral jako nejlepší a učitel je ještě neokomentoval.
        """
        rows = self.conn().execute(
            """SELECT s.id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id, s.comment, s.starred,
                      st.name AS student_name, a.id AS assignment_id, a.title, a.teacher_token,
                      json_extract(s.result, '$.summary.measures_to_fix') AS measures_to_fix,
                      json_extract(s.result, '$.summary.measures_warn') AS measures_warn,
                      json_extract(s.result, '$.tempo.played_bpm') AS played_bpm,
                      json_extract(s.result, '$.mismatch') AS mismatch
               FROM submission s JOIN assignment a ON a.id = s.assignment_id LEFT JOIN student st ON st.id = s.student_id
               WHERE (?1 IS NULL OR s.student_id = ?1) AND (?3 = 0 OR (s.starred = 1 AND s.comment IS NULL))
               ORDER BY s.created_at DESC LIMIT ?2""",
            (student_id, limit, int(to_check)),
        ).fetchall()
        return [dict(r) for r in rows]

    # --- žáci --------------------------------------------------------------
    def create_student(self, id: str, name: str, token: str) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO student (id, name, token, created_at) VALUES (?,?,?,?)", (id, name, token, now()))

    def students(self) -> list[dict]:
        rows = self.conn().execute(
            """SELECT st.*, (SELECT username FROM account WHERE student_id = st.id) AS username, COUNT(s.id) AS n_submissions, SUM(s.duration_s) AS total_s, MAX(s.created_at) AS last_submission_at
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
            f"""SELECT p.*, st.name AS student_name, st.token AS home_token, a.title, a.tempo_bpm, a.teacher_token, a.preset, a.per_week, a.note,
                       (SELECT COUNT(*) FROM submission s WHERE s.assignment_id = p.assignment_id AND s.student_id = p.student_id AND s.comment_seen = 0) AS new_comments,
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
            """SELECT s.id, s.assignment_id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id, s.comment, s.comment_seen, s.starred, st.name AS student_name
               FROM submission s LEFT JOIN student st ON st.id = s.student_id WHERE s.assignment_id = ? ORDER BY s.created_at DESC""",
            (assignment_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def practice_times(self, student_id: str) -> dict[str, list[str]]:
        """Úkol -> časy nahrávek za posledních 8 dní (pro počítadlo cvičení v týdnu)."""
        since = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat(timespec="seconds")
        out: dict[str, list[str]] = {}
        for r in self.conn().execute("SELECT assignment_id, created_at FROM submission WHERE student_id = ? AND created_at >= ?", (student_id, since)):
            out.setdefault(r["assignment_id"], []).append(r["created_at"])
        return out

    def set_comment(self, id: str, comment: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET comment = ?, comment_seen = ? WHERE id = ?", (comment, int(comment is None), id))

    def comment_seen(self, id: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET comment_seen = 1 WHERE id = ? AND comment_seen = 0", (id,))

    def set_star(self, id: str, assignment_id: str, student_id: str, on: bool) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET starred = 0 WHERE assignment_id = ? AND student_id = ?", (assignment_id, student_id))
            c.execute("UPDATE submission SET starred = ? WHERE id = ?", (int(on), id))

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
