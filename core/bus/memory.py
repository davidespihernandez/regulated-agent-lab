"""Session memory: the ONLY place a conversation is stored. Specialists never see it.

Two backends with the same four functions:

- **Postgres**, when the Astro Postgres sidecar is attached (Astro injects POSTGRES_HOST, _PORT, _DB, _USER and
  _PASSWORD into the agent). The data lives in a volume, so it survives the container being recreated.
- **SQLite** otherwise (plain Python on your machine). It is a file, and inside a container it is lost with it.

`LAB_MEMORY=sqlite|postgres` forces one; the default `auto` picks Postgres when POSTGRES_HOST is set.

PRIVACY: this table stores the user's questions and the answers, which can contain patient data. Keep it only as
long as the conversation needs it: `forget(session_id)` deletes one conversation, `purge(days)` deletes old ones.
"""

import os
import sqlite3
import time
from pathlib import Path

DB = Path(os.environ.get("LAB_SESSIONS_DB", "data/sessions.db"))


def backend() -> str:
    choice = os.environ.get("LAB_MEMORY", "auto").lower()
    if choice not in ("auto", "sqlite", "postgres"):
        raise ValueError(f"LAB_MEMORY must be auto, sqlite or postgres, got {choice!r}")
    if choice == "auto":
        return "postgres" if os.environ.get("POSTGRES_HOST") else "sqlite"
    return choice


def _pg():
    import psycopg  # imported here so the plain-Python mode does not need it

    e = os.environ
    con = psycopg.connect(host=e["POSTGRES_HOST"], port=e.get("POSTGRES_PORT", "5432"), dbname=e["POSTGRES_DB"],
                          user=e["POSTGRES_USER"], password=e["POSTGRES_PASSWORD"], connect_timeout=10)
    con.execute("CREATE TABLE IF NOT EXISTS turns (session_id text, ts double precision, question text, answer text)")
    con.execute("CREATE INDEX IF NOT EXISTS turns_session ON turns (session_id, ts)")
    return con


def _lite() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS turns (session_id TEXT, ts REAL, question TEXT, answer TEXT)")
    return con


def _run(sql: str, args: tuple = (), fetch: bool = False):
    """Run one statement on the chosen backend. `sql` uses ? placeholders; they become %s for Postgres."""
    if backend() == "postgres":
        con = _pg()
        try:
            with con:
                cur = con.execute(sql.replace("?", "%s"), args)
                return cur.fetchall() if fetch else cur.rowcount
        finally:
            con.close()
    con = _lite()
    try:
        with con:
            cur = con.execute(sql, args)
            return cur.fetchall() if fetch else cur.rowcount
    finally:
        con.close()


def load(session_id: str, last: int = 3) -> list[tuple[str, str]]:
    rows = _run("SELECT question, answer FROM turns WHERE session_id=? ORDER BY ts DESC LIMIT ?",
                (session_id, last), fetch=True)
    return [(q, a) for q, a in rows][::-1]


def append(session_id: str, question: str, answer: str) -> None:
    _run("INSERT INTO turns VALUES (?,?,?,?)", (session_id, time.time(), question, answer))


def forget(session_id: str) -> int:
    """Delete one conversation. Returns how many turns were removed."""
    return _run("DELETE FROM turns WHERE session_id=?", (session_id,))


def purge(days: float) -> int:
    """Delete every turn older than `days` days, for every session. Returns how many were removed."""
    return _run("DELETE FROM turns WHERE ts < ?", (time.time() - days * 86400,))
