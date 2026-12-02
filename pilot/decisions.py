import json
import os
from datetime import date, timedelta

from . import db

STATUSES = ("approved", "skipped", "applied", "interviewing", "offer", "closed")
ACTIVE = ("approved", "applied", "interviewing", "offer")
DISMISSED = ("skipped", "closed")
APPLIED_ONWARD = ("applied", "interviewing", "offer")
NUDGE_DAYS = 7

SELECT = (
    "SELECT j.*, s.score, s.verdict, s.matches, s.gaps,"
    " d.status, d.note, d.next_action_at, d.applied_at"
    " FROM jobs j JOIN scores s ON s.job_id = j.id"
    " LEFT JOIN decisions d ON d.job_id = j.id"
)


def _decode(row):
    data = dict(row)
    data["matches"] = json.loads(data.get("matches") or "[]")
    data["gaps"] = json.loads(data.get("gaps") or "[]")
    data["status"] = data.get("status") or "new"
    return data


def get(conn, job_id):
    row = conn.execute(
        "SELECT * FROM decisions WHERE job_id = ?", (job_id,)
    ).fetchone()
    return dict(row) if row else None


def status_of(conn, job_id):
    row = get(conn, job_id)
    return row["status"] if row else "new"


def set_status(conn, job_id, status, note=None, next_action_at=None):
    if status not in STATUSES:
        raise ValueError(f"unknown status {status!r}")
    existing = get(conn, job_id) or {}
    applied_at = existing.get("applied_at")
    if status in APPLIED_ONWARD and not applied_at:
        applied_at = db.now()
    if next_action_at is None:
        next_action_at = existing.get("next_action_at")
        if status == "applied" and not next_action_at:
            next_action_at = (db.today() + timedelta(days=NUDGE_DAYS)).isoformat()
    if note is None:
        note = existing.get("note")
    conn.execute(
        "INSERT OR REPLACE INTO decisions"
        " (job_id, status, note, next_action_at, applied_at, decided_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (job_id, status, note, next_action_at, applied_at, db.now()),
    )
    conn.commit()
    return get(conn, job_id)


# Newest first, because a posting's age is the thing you cannot get back: India
# software roles routinely take 500-2,000 applications within 72 hours and teams
# pause the listing long before a high-scoring stale one is worth opening.
# `PILOT_SORT=score` restores ranking by fit.
#
# `posted_at IS NULL` leads the sort so undated postings land at the BOTTOM
# rather than the top - SQLite would otherwise order NULLs first.
ORDER_BY_DATE = "j.posted_at IS NULL, j.posted_at DESC, s.score DESC"
ORDER_BY_SCORE = "s.score DESC, j.posted_at IS NULL, j.posted_at DESC"


def queue_order():
    return ORDER_BY_SCORE if os.getenv("PILOT_SORT", "date").lower() == "score" \
        else ORDER_BY_DATE


def rows(conn, job_ids):
    """Decoded scored rows for these job ids, best score first."""
    if not job_ids:
        return []
    marks = ",".join("?" * len(job_ids))
    found = conn.execute(f"{SELECT} WHERE j.id IN ({marks}) ORDER BY s.score DESC",
                         list(job_ids)).fetchall()
    return [_decode(r) for r in found]


def review_queue(conn, min_score):
    rows = conn.execute(
        f"{SELECT} WHERE d.job_id IS NULL AND s.score >= ?"
        f" ORDER BY {queue_order()}", (min_score,)
    ).fetchall()
    return [_decode(r) for r in rows]


def below_threshold(conn, min_score):
    rows = conn.execute(
        f"{SELECT} WHERE d.job_id IS NULL AND s.score < ?"
        f" ORDER BY {queue_order()}", (min_score,)
    ).fetchall()
    return [_decode(r) for r in rows]


def reset_all(conn):
    """Clear every recorded decision. Returns what was removed."""
    before = {r[0]: r[1] for r in conn.execute(
        "SELECT status, COUNT(*) FROM decisions GROUP BY status")}
    conn.execute("DELETE FROM decisions")
    conn.commit()
    return before


def pipeline(conn):
    marks = ",".join("?" * len(ACTIVE))
    rows = conn.execute(
        f"{SELECT} WHERE d.status IN ({marks})"
        " ORDER BY d.next_action_at IS NULL, d.next_action_at, s.score DESC", ACTIVE
    ).fetchall()
    return [_decode(r) for r in rows]


def by_status(conn, statuses):
    if not statuses:
        return []
    marks = ",".join("?" * len(statuses))
    rows = conn.execute(
        f"{SELECT} WHERE d.status IN ({marks})"
        " ORDER BY d.next_action_at IS NULL, d.next_action_at, s.score DESC",
        tuple(statuses)
    ).fetchall()
    return [_decode(r) for r in rows]


def nudges(conn, today=None):
    stamp = (today or db.today()).isoformat()
    marks = ",".join("?" * len(ACTIVE))
    rows = conn.execute(
        f"{SELECT} WHERE d.status IN ({marks})"
        " AND d.next_action_at IS NOT NULL AND d.next_action_at <= ?"
        " ORDER BY d.next_action_at", (*ACTIVE, stamp)
    ).fetchall()
    return [_decode(r) for r in rows]


def recent_examples(conn, limit=20):
    rows = conn.execute(
        "SELECT j.company, j.title, d.status FROM decisions d"
        " JOIN jobs j ON j.id = d.job_id"
        " WHERE d.status IN ('approved', 'skipped')"
        " ORDER BY d.decided_at DESC, d.job_id DESC LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def counts(conn, min_score):
    base = db.counts(conn)
    tally = dict(conn.execute(
        "SELECT status, COUNT(*) FROM decisions GROUP BY status"
    ).fetchall())
    base.update({
        "review": len(review_queue(conn, min_score)),
        "approved": tally.get("approved", 0),
        "applied": sum(tally.get(s, 0) for s in APPLIED_ONWARD),
        "skipped": tally.get("skipped", 0),
        "nudge": len(nudges(conn)),
    })
    return base
