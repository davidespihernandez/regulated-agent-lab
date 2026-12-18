"""Session memory: the ONLY place a conversation is stored. Specialists never see it.

SQLite (standard library) is enough on the host. In Astro the same two functions would talk to the
Postgres sidecar instead.
"""

import os
import sqlite3
import time
from pathlib import Path

DB = Path(os.environ.get("LAB_SESSIONS_DB", "data/sessions.db"))


def _conn() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS turns (session_id TEXT, ts REAL, question TEXT, answer TEXT)")
    return con


def load(session_id: str, last: int = 3) -> list[tuple[str, str]]:
    with _conn() as con:
        rows = con.execute(
            "SELECT question, answer FROM turns WHERE session_id=? ORDER BY ts DESC LIMIT ?", (session_id, last)
        ).fetchall()
    return rows[::-1]


def append(session_id: str, question: str, answer: str) -> None:
    with _conn() as con:
        con.execute("INSERT INTO turns VALUES (?,?,?,?)", (session_id, time.time(), question, answer))
