"""SQLite úložiště: úkoly a nahrávky. Soubory leží na disku v DATA_DIR."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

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
CREATE TABLE IF NOT EXISTS piece (  -- skladby nahrané učitelem
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    musicxml_path TEXT NOT NULL,
    tempo_bpm REAL NOT NULL,
    sample_path TEXT,               -- ukázka, jak to má znít
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS lesson (  -- zapsaná hodina; úkoly platí od hodiny do hodiny
    id TEXT PRIMARY KEY,
    student_id TEXT NOT NULL REFERENCES student(id) ON DELETE CASCADE,
    held_at TEXT NOT NULL,
    next_date TEXT,                 -- RRRR-MM-DD
    note TEXT NOT NULL,             -- vidí i žák
    private_note TEXT NOT NULL,     -- jen učitel
    review TEXT NOT NULL            -- JSON: jak dopadly úkoly od minula a co s nimi dál
);
CREATE INDEX IF NOT EXISTS lesson_student ON lesson(student_id, held_at);
CREATE TABLE IF NOT EXISTS badge (  -- získané stupně odznaků, už se neodebírají
    student_id TEXT NOT NULL REFERENCES student(id) ON DELETE CASCADE,
    key TEXT NOT NULL,
    level INTEGER NOT NULL,
    PRIMARY KEY (student_id, key)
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
        ("teacher_seen", "INTEGER NOT NULL DEFAULT 0"),
        ("starred", "INTEGER NOT NULL DEFAULT 0"),  # žák ji vybral jako nejlepší, nejvýš jedna na úkol
    ],
    "assignment_student": [("skip", "TEXT")],  # co si žák ve svém pohledu vypnul (JSON); NULL = podle učitele
    "assignment": [("goal", "INTEGER"), ("ended_at", "TEXT"), ("note", "TEXT"), ("piece_id", "TEXT REFERENCES piece(id) ON DELETE SET NULL")],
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
            if "per_week" in {r["name"] for r in c.execute("PRAGMA table_info(assignment)")}:
                c.execute("ALTER TABLE assignment RENAME COLUMN per_week TO goal")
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
        return [{**dict(r), "thresholds": json.loads(r["thresholds"])} for r in self.conn().execute("SELECT * FROM assignment ORDER BY created_at")]

    def update_assignment(self, id: str, **fields) -> None:
        if "thresholds" in fields:
            fields["thresholds"] = json.dumps(fields["thresholds"])
        with self.conn() as c:
            c.execute(f"UPDATE assignment SET {', '.join(f'{k} = ?' for k in fields)} WHERE id = ?", (*fields.values(), id))

    def delete_assignment(self, id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM assignment WHERE id = ?", (id,))  # nahrávky smaže ON DELETE CASCADE

    # --- skladby -----------------------------------------------------------
    def create_piece(self, id: str, title: str, musicxml_path: str, tempo_bpm: float, sample_path: str | None = None) -> None:
        with self.conn() as c:
            c.execute("INSERT INTO piece VALUES (?,?,?,?,?,?)", (id, title, musicxml_path, tempo_bpm, sample_path, now()))

    def pieces(self) -> list[dict]:
        return [dict(r) for r in self.conn().execute("SELECT * FROM piece ORDER BY title")]

    def piece(self, id: str | None) -> dict | None:
        r = self.conn().execute("SELECT * FROM piece WHERE id = ?", (id,)).fetchone()
        return dict(r) if r else None

    def set_sample(self, id: str, path: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE piece SET sample_path = ? WHERE id = ?", (path, id))

    def delete_piece(self, id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM piece WHERE id = ?", (id,))  # zadané úkoly mají vlastní kopii not

    # --- jednorázové převody dat ---------------------------------------------
    def version(self) -> int:
        return self.conn().execute("PRAGMA user_version").fetchone()[0]

    def set_version(self, v: int) -> None:
        with self.conn() as c:
            c.execute(f"PRAGMA user_version = {int(v)}")

    def split_assignment(self, old: dict, new: dict, student_id: str, paths: dict[str, str]) -> None:
        """Přesune jednoho žáka i s nahrávkami (id -> nová cesta) z úkolu `old` do jeho kopie `new`."""
        row = {**old, **new, "thresholds": json.dumps(old["thresholds"])}
        with self.conn() as c:
            c.execute(f"INSERT INTO assignment ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            c.execute("UPDATE assignment_student SET assignment_id = ? WHERE assignment_id = ? AND student_id = ?", (new["id"], old["id"], student_id))
            for sid, path in paths.items():
                c.execute("UPDATE submission SET assignment_id = ?, audio_path = ? WHERE id = ?", (new["id"], path, sid))

    def submission_list(self, student_id: str | None = None, limit: int = 500) -> list[dict]:
        """Nahrávky napříč úkoly (nebo jednoho žáka) od nejnovější, bez podrobného výsledku."""
        rows = self.conn().execute(
            """SELECT s.id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id, s.comment, s.starred, s.teacher_seen,
                      st.name AS student_name, a.id AS assignment_id, a.title, a.teacher_token,
                      json_extract(s.result, '$.summary.measures_to_fix') AS measures_to_fix,
                      json_extract(s.result, '$.summary.measures_played') AS measures_played,
                      json_array_length(s.result, '$.measures') AS measures_total,
                      json_extract(s.result, '$.summary.measures_warn') AS measures_warn,
                      json_extract(s.result, '$.tempo.played_bpm') AS played_bpm,
                      json_extract(s.result, '$.audio_only') AS audio_only,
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
            c.execute("INSERT OR IGNORE INTO assignment_student (assignment_id, student_id, token) VALUES (?,?,?)", (assignment_id, student_id, token))

    def assigned(self, field: str, value: str) -> list[dict]:
        """Dvojice žák–úkol podle student_id, assignment_id nebo tokenu odkazu."""
        assert field in ("student_id", "assignment_id", "token")
        rows = self.conn().execute(
            f"""SELECT p.*, st.name AS student_name, st.token AS home_token, a.title, a.musicxml_path, a.tempo_bpm, a.teacher_token, a.preset, a.thresholds, a.goal, a.note, a.ended_at,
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

    def set_student_skip(self, assignment_id: str, student_id: str, skip: list[str] | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE assignment_student SET skip = ? WHERE assignment_id = ? AND student_id = ?", (None if skip is None else json.dumps(skip), assignment_id, student_id))

    def submissions(self, assignment_id: str) -> list[dict]:
        rows = self.conn().execute(
            """SELECT s.id, s.assignment_id, s.created_at, s.status, s.error, s.summary, s.duration_s, s.student_id, s.comment, s.comment_seen, s.starred, s.audio_path, st.name AS student_name,
                      json_extract(s.result, '$.summary.measures_to_fix') AS measures_to_fix,
                      json_extract(s.result, '$.summary.measures_played') AS measures_played,
                      json_array_length(s.result, '$.measures') AS measures_total, json_extract(s.result, '$.mismatch') AS mismatch
               FROM submission s LEFT JOIN student st ON st.id = s.student_id WHERE s.assignment_id = ? ORDER BY s.created_at DESC""",
            (assignment_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def played(self, student_id: str) -> dict[str, int]:
        """Úkol -> kolikrát ho žák zahrál od poslední hodiny. Nepočítá nepovedené nahrávky ani ty, kde nesedí noty."""
        last = self.lessons(student_id)[:1]
        rows = self.conn().execute(
            """SELECT assignment_id, COUNT(*) AS n FROM submission WHERE student_id = ? AND created_at > ?
               AND status != 'failed' AND COALESCE(json_extract(result, '$.mismatch'), 0) = 0 GROUP BY assignment_id""",
            (student_id, last[0]["held_at"] if last else ""),
        )
        return {r["assignment_id"]: r["n"] for r in rows}

    def earned(self, student_id: str) -> dict[str, int]:
        return {r["key"]: r["level"] for r in self.conn().execute("SELECT key, level FROM badge WHERE student_id = ?", (student_id,))}

    def save_badges(self, student_id: str, levels: dict[str, int]) -> None:
        with self.conn() as c:
            c.executemany(
                "INSERT INTO badge VALUES (?,?,?) ON CONFLICT (student_id, key) DO UPDATE SET level = MAX(level, excluded.level)",
                [(student_id, k, v) for k, v in levels.items()],
            )

    def requeue_all(self) -> None:
        """Vyhodnotí znovu všechny hotové nahrávky (po změně toho, co výsledek obsahuje)."""
        with self.conn() as c:
            c.execute("UPDATE submission SET status = 'queued' WHERE status = 'done'")

    # --- hodiny ------------------------------------------------------------
    def lessons(self, student_id: str) -> list[dict]:
        rows = self.conn().execute("SELECT * FROM lesson WHERE student_id = ? ORDER BY held_at DESC", (student_id,))
        return [{**dict(r), "review": json.loads(r["review"])} for r in rows]

    def save_lesson(self, lesson: dict, tasks: dict[str, dict]) -> None:
        """Zapíše hodinu a zároveň upraví úkoly (id -> změněné sloupce)."""
        row = {**lesson, "held_at": now(), "review": json.dumps(lesson["review"], ensure_ascii=False)}
        with self.conn() as c:
            c.execute(f"INSERT INTO lesson ({','.join(row)}) VALUES ({','.join('?' * len(row))})", tuple(row.values()))
            for aid, f in tasks.items():
                c.execute("UPDATE assignment SET goal = ?, note = ?, ended_at = ? WHERE id = ?", (f["goal"], f["note"], None if f["keep"] else row["held_at"], aid))

    def update_lesson(self, id: str, note: str, private_note: str, next_date: str | None) -> bool:
        with self.conn() as c:
            return c.execute("UPDATE lesson SET note = ?, private_note = ?, next_date = ? WHERE id = ?", (note, private_note, next_date, id)).rowcount > 0

    def delete_lesson(self, id: str) -> None:
        with self.conn() as c:
            c.execute("DELETE FROM lesson WHERE id = ?", (id,))

    def set_comment(self, id: str, comment: str | None) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET comment = ?, comment_seen = ? WHERE id = ?", (comment, int(comment is None), id))

    def comment_seen(self, id: str) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET comment_seen = 1 WHERE id = ? AND comment_seen = 0", (id,))

    def set_teacher_seen(self, id: str, on: bool) -> None:
        with self.conn() as c:
            c.execute("UPDATE submission SET teacher_seen = ? WHERE id = ?", (int(on), id))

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
