"""
Persistence layer: SQLite database with two tables.

- submissions: one row per piece of content submitted, holding the
  current classification + appeal status. Looked up by content_id when
  an appeal comes in.
- audit_log: append-only structured log of every classification and
  appeal event. This is the canonical audit trail surfaced by GET /log.
"""

import json
import os
import sqlite3
from datetime import datetime, timezone

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "provenance_guard.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS submissions (
            content_id TEXT PRIMARY KEY,
            creator_id TEXT,
            text TEXT,
            timestamp TEXT,
            llm_score REAL,
            stylometric_score REAL,
            confidence_score REAL,
            attribution TEXT,
            label TEXT,
            status TEXT,
            appeal_reasoning TEXT,
            appeal_timestamp TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content_id TEXT,
            event_type TEXT,
            timestamp TEXT,
            payload TEXT
        )
        """
    )
    conn.commit()
    conn.close()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def save_submission(record: dict) -> None:
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO submissions
            (content_id, creator_id, text, timestamp, llm_score, stylometric_score,
             confidence_score, attribution, label, status, appeal_reasoning, appeal_timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
        """,
        (
            record["content_id"],
            record["creator_id"],
            record["text"],
            record["timestamp"],
            record["llm_score"],
            record["stylometric_score"],
            record["confidence_score"],
            record["attribution"],
            record["label"],
            record["status"],
        ),
    )
    conn.commit()
    conn.close()


def log_event(content_id: str, event_type: str, payload: dict) -> None:
    conn = get_conn()
    conn.execute(
        "INSERT INTO audit_log (content_id, event_type, timestamp, payload) VALUES (?, ?, ?, ?)",
        (content_id, event_type, now_iso(), json.dumps(payload)),
    )
    conn.commit()
    conn.close()


def get_submission(content_id: str):
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM submissions WHERE content_id = ?", (content_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def update_appeal(content_id: str, reasoning: str, timestamp: str) -> None:
    conn = get_conn()
    conn.execute(
        "UPDATE submissions SET status = ?, appeal_reasoning = ?, appeal_timestamp = ? "
        "WHERE content_id = ?",
        ("under_review", reasoning, timestamp, content_id),
    )
    conn.commit()
    conn.close()


def get_recent_log(limit: int = 20):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    entries = []
    for row in rows:
        entry = json.loads(row["payload"])
        entry["event_type"] = row["event_type"]
        entry["log_id"] = row["id"]
        entries.append(entry)
    return entries
