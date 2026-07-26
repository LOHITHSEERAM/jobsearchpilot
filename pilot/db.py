import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "pilot.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id            INTEGER PRIMARY KEY,
  source        TEXT NOT NULL,
  source_id     TEXT NOT NULL,
  company       TEXT NOT NULL,
  title         TEXT NOT NULL,
  location      TEXT,
  url           TEXT NOT NULL,
  posted_at     TEXT,
  jd_text       TEXT,
  content_hash  TEXT NOT NULL,
  fetched_at    TEXT NOT NULL,
  first_seen_at TEXT NOT NULL,
  UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS scores (
  job_id     INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  score      INTEGER NOT NULL,
  verdict    TEXT NOT NULL,
  matches    TEXT NOT NULL,
  gaps       TEXT NOT NULL,
  model      TEXT NOT NULL,
  scored_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
  job_id         INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  status         TEXT NOT NULL,
  note           TEXT,
  next_action_at TEXT,
  applied_at     TEXT,
  decided_at     TEXT NOT NULL
);
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path=None):
    conn = sqlite3.connect(str(path or DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def content_hash(job):
    payload = f"{job.title}\n{job.jd_text or ''}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def upsert_job(conn, job):
    digest = content_hash(job)
    stamp = now()
    row = conn.execute(
        "SELECT id, content_hash FROM jobs WHERE source = ? AND source_id = ?",
        (job.source, job.source_id),
    ).fetchone()

    if row is None:
        cursor = conn.execute(
            "INSERT INTO jobs (source, source_id, company, title, location, url,"
            " posted_at, jd_text, content_hash, fetched_at, first_seen_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (job.source, job.source_id, job.company, job.title, job.location,
             job.url, job.posted_at, job.jd_text, digest, stamp, stamp),
        )
        conn.commit()
        return cursor.lastrowid

    job_id = row["id"]
    if row["content_hash"] != digest:
        conn.execute("DELETE FROM scores WHERE job_id = ?", (job_id,))
    conn.execute(
        "UPDATE jobs SET company = ?, title = ?, location = ?, url = ?,"
        " posted_at = ?, jd_text = ?, content_hash = ?, fetched_at = ?"
        " WHERE id = ?",
        (job.company, job.title, job.location, job.url, job.posted_at,
         job.jd_text, digest, stamp, job_id),
    )
    conn.commit()
    return job_id


def unscored_jobs(conn):
    return conn.execute(
        "SELECT j.* FROM jobs j LEFT JOIN scores s ON s.job_id = j.id"
        " WHERE s.job_id IS NULL"
    ).fetchall()


def all_jobs(conn):
    return conn.execute("SELECT * FROM jobs").fetchall()


def save_score(conn, score):
    conn.execute(
        "INSERT OR REPLACE INTO scores"
        " (job_id, score, verdict, matches, gaps, model, scored_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (score.job_id, score.score, score.verdict, json.dumps(score.matches),
         json.dumps(score.gaps), score.model, now()),
    )
    conn.commit()


def ranked(conn):
    rows = conn.execute(
        "SELECT j.*, s.score, s.verdict, s.matches, s.gaps"
        " FROM scores s JOIN jobs j ON j.id = s.job_id"
        " ORDER BY s.score DESC, j.posted_at DESC"
    ).fetchall()
    return [_decode(r) for r in rows]


def counts(conn):
    total = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    scored = conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0]
    today = datetime.now(timezone.utc).date().isoformat()
    fresh = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE first_seen_at LIKE ?", (f"{today}%",)
    ).fetchone()[0]
    return {"total": total, "scored": scored, "new_today": fresh}


def _decode(row):
    data = dict(row)
    data["matches"] = json.loads(data["matches"])
    data["gaps"] = json.loads(data["gaps"])
    return data
