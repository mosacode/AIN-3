"""SQLite storage: the call list, every call attempt (trace) and the saved preferences."""

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from . import config, phone

SCHEMA = """
CREATE TABLE IF NOT EXISTS numbers (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    number      TEXT NOT NULL UNIQUE,
    label       TEXT,
    flag        TEXT NOT NULL DEFAULT 'eligible'
                CHECK (flag IN ('eligible', 'answered', 'opt_out')),
    answered_on TEXT,          -- local date of the last answered call
    persona     TEXT           -- scripted caller used for simulated calls
);

-- One row per call attempt, including blocked ones. This is the trace.
CREATE TABLE IF NOT EXISTS calls (
    call_id        TEXT PRIMARY KEY,
    number         TEXT NOT NULL,   -- as given (may be missing / not on the list)
    case_id        TEXT,
    mode           TEXT NOT NULL,   -- simulated | web | eval
    provider       TEXT NOT NULL,   -- gemini | offline-rules
    prompt_version TEXT NOT NULL,
    started_at     TEXT NOT NULL,
    ended_at       TEXT,
    status         TEXT NOT NULL,   -- in_progress | completed | no_answer | blocked | failed
    transcript     TEXT NOT NULL DEFAULT '[]',
    intent         TEXT,            -- JSON object extracted from the whole conversation
    gate_result    TEXT,            -- JSON: pre-call gate + write gate
    write_status   TEXT,            -- written | not_written
    write_reason   TEXT
);

CREATE TABLE IF NOT EXISTS preferences (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    call_id             TEXT NOT NULL UNIQUE REFERENCES calls(call_id),
    number              TEXT NOT NULL,
    prompt_version      TEXT NOT NULL,
    intent              TEXT NOT NULL,
    make                TEXT,
    body_type_or_model  TEXT,
    budget              TEXT,
    complete            INTEGER NOT NULL,
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_runs (
    day         TEXT PRIMARY KEY,   -- one daily job per local day
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    mode        TEXT NOT NULL,
    summary     TEXT
);
"""


@contextmanager
def connect(path: str | Path | None = None):
    target = Path(path or config.DB_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(path: str | Path | None = None, *, seed: bool = False) -> None:
    with connect(path) as db:
        db.executescript(SCHEMA)
        if seed:
            seed_numbers(db)


def seed_numbers(db: sqlite3.Connection) -> int:
    """Insert the demo list (fake numbers) once; existing rows are left alone."""
    path = config.DATA_DIR / "seed_numbers.json"
    added = 0
    for row in json.loads(path.read_text(encoding="utf-8")):
        number = phone.normalize(row["number"])
        cursor = db.execute(
            "INSERT OR IGNORE INTO numbers (number, label, flag, persona) VALUES (?, ?, ?, ?)",
            (number, row.get("label"), row.get("flag", "eligible"), row.get("persona")),
        )
        added += cursor.rowcount
    return added


def rows(db: sqlite3.Connection, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in db.execute(sql, params).fetchall()]
