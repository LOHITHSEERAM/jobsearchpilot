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

-- The eligibility verdict, recorded before any model is called. The knockout
-- question is the only documented automatic rejection in the modern stack, and
-- it fires on a form answer at submission without ever reading the resume. A
-- hard_no here means no score and no tailored resume is spent on the posting.
CREATE TABLE IF NOT EXISTS knockouts (
  job_id       INTEGER PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
  verdict      TEXT NOT NULL,
  blockers     TEXT NOT NULL,
  must_answer  TEXT NOT NULL,
  form_read    INTEGER NOT NULL,
  checked_at   TEXT NOT NULL
);
"""


def now():
    """Local time, carrying its UTC offset.

    This used to return UTC while decisions.py computed the follow-up nudge and
    the "due today" query from `date.today()`, which is local. In IST those two
    clocks disagree for the first five and a half hours of every day: a job
    marked applied at 02:00 IST recorded yesterday's date and then got an
    effective eight-day nudge instead of seven.

    Local-with-offset keeps the stamp unambiguous while making the DATE in it
    the same date the user is living in. Rows written earlier carry +00:00 and
    still parse.
    """
    return datetime.now().astimezone().isoformat(timespec="seconds")


def today():
    """The date `now()` falls on. Use this, never date.today(), so a single
    clock drives both the timestamps and the day arithmetic."""
    return datetime.now().astimezone().date()


def connect(path=None, threads=False):
    """threads=True for the threaded server: the connection is then shared
    across handler threads, which serialise on Handler.lock."""
    conn = sqlite3.connect(str(path or DB_PATH), check_same_thread=not threads)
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
    """Jobs with no score yet, excluding ones already ruled ineligible.

    Scoring costs a model call per posting, so a known hard_no is dropped here
    rather than paid for and discarded later.
    """
    return conn.execute(
        "SELECT j.* FROM jobs j"
        " LEFT JOIN scores s ON s.job_id = j.id"
        " LEFT JOIN knockouts k ON k.job_id = j.id"
        " WHERE s.job_id IS NULL"
        "   AND (k.verdict IS NULL OR k.verdict != 'hard_no')"
    ).fetchall()


def ungated_jobs(conn):
    return conn.execute(
        "SELECT j.* FROM jobs j LEFT JOIN knockouts k ON k.job_id = j.id"
        " WHERE k.job_id IS NULL"
    ).fetchall()


def save_knockout(conn, job_id, verdict):
    conn.execute(
        "INSERT OR REPLACE INTO knockouts"
        " (job_id, verdict, blockers, must_answer, form_read, checked_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, verdict["verdict"], json.dumps(verdict["blockers"]),
         json.dumps(verdict["must_answer"]), int(verdict["form_was_read"]), now()),
    )
    conn.commit()


def knockout_for(conn, job_id):
    row = conn.execute("SELECT * FROM knockouts WHERE job_id = ?",
                       (job_id,)).fetchone()
    if row is None:
        return None
    data = dict(row)
    data["blockers"] = json.loads(data["blockers"])
    data["must_answer"] = json.loads(data["must_answer"])
    return data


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
    # Same clock as now(), so "new today" means the user's today.
    fresh = conn.execute(
        "SELECT COUNT(*) FROM jobs WHERE first_seen_at LIKE ?",
        (f"{today().isoformat()}%",)
    ).fetchone()[0]
    return {"total": total, "scored": scored, "new_today": fresh}


def _decode(row):
    data = dict(row)
    data["matches"] = json.loads(data["matches"])
    data["gaps"] = json.loads(data["gaps"])
    return data
