"""SQLite persistence for the portfolio site.

One tiny file-backed database, created on first use. Three tables:
  messages  — contact-form submissions
  likes     — per-project like counts (project_id is the source of truth)
  counters  — simple named integer counters (e.g. total page views)

WAL mode lets the single writer coexist with concurrent readers, which is
plenty for a personal site and mirrors the movie-reservation design.
"""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
import os
from pathlib import Path

DB_PATH = Path(os.environ.get("DATA_DIR", Path(__file__).parent)) / "portfolio.db"
PROJECTS_PATH = Path(__file__).with_name("projects.json")


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextlib.contextmanager
def transaction(conn: sqlite3.Connection):
    """Write transaction: BEGIN IMMEDIATE serialises writers."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.rollback()
        raise
    else:
        conn.commit()


def load_projects() -> list[dict]:
    return json.loads(PROJECTS_PATH.read_text(encoding="utf-8"))


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL,
            email      TEXT NOT NULL,
            body       TEXT NOT NULL,
            ip         TEXT,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS likes (
            project_id TEXT PRIMARY KEY,
            count      INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS counters (
            key   TEXT PRIMARY KEY,
            value INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS project_likes (
            project_id  TEXT NOT NULL REFERENCES likes(project_id),
            visitor_key TEXT NOT NULL,
            created_at  INTEGER NOT NULL,
            PRIMARY KEY (project_id, visitor_key)
        );
        """
    )
    # Seed a likes row for every known project so ids are validated by presence.
    with transaction(conn):
        for p in load_projects():
            conn.execute(
                "INSERT OR IGNORE INTO likes (project_id, count) VALUES (?, 0)",
                (p["id"],),
            )
        conn.execute(
            "INSERT OR IGNORE INTO counters (key, value) VALUES ('views', 0)"
        )


# ---- messages ----
def add_message(conn, name: str, email: str, body: str, ip: str | None) -> int:
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO messages (name, email, body, ip, created_at) VALUES (?,?,?,?,?)",
            (name, email, body, ip, int(time.time())),
        )
        return cur.lastrowid


def list_messages(conn, limit: int = 100) -> list[dict]:
    rows = conn.execute(
        "SELECT id, name, email, body, created_at FROM messages ORDER BY id DESC LIMIT ?",
        (limit,),
    ).fetchall()
    return [dict(r) for r in rows]


def message_count(conn) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM messages").fetchone()["n"]


# ---- likes ----
def all_likes(conn) -> dict[str, int]:
    rows = conn.execute("SELECT project_id, count FROM likes").fetchall()
    return {r["project_id"]: r["count"] for r in rows}


def like_project(conn, project_id: str, visitor_key: str) -> tuple[int, bool] | None:
    """Increment a project's like count. Returns new count, or None if the id
    is unknown — the seeded rows are the allow-list, so unknown ids can't
    create arbitrary rows."""
    with transaction(conn):
        row = conn.execute(
            "SELECT count FROM likes WHERE project_id = ?", (project_id,)
        ).fetchone()
        if row is None:
            return None
        cur = conn.execute(
            "INSERT OR IGNORE INTO project_likes (project_id, visitor_key, created_at) "
            "VALUES (?, ?, ?)", (project_id, visitor_key, int(time.time()))
        )
        added = cur.rowcount == 1
        if added:
            conn.execute(
                "UPDATE likes SET count = count + 1 WHERE project_id = ?", (project_id,)
            )
        return row["count"] + int(added), added


def top_liked(conn, n: int = 3) -> list[dict]:
    rows = conn.execute(
        "SELECT project_id, count FROM likes WHERE count > 0 ORDER BY count DESC LIMIT ?",
        (n,),
    ).fetchall()
    return [dict(r) for r in rows]


# ---- counters ----
def bump_counter(conn, key: str) -> int:
    with transaction(conn):
        conn.execute(
            "INSERT INTO counters (key, value) VALUES (?, 1) "
            "ON CONFLICT(key) DO UPDATE SET value = value + 1",
            (key,),
        )
        return conn.execute(
            "SELECT value FROM counters WHERE key = ?", (key,)
        ).fetchone()["value"]


def get_counter(conn, key: str) -> int:
    row = conn.execute("SELECT value FROM counters WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else 0
