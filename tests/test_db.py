import pytest

from pilot import db
from pilot.models import Job, Score


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def job(**kw):
    base = dict(
        source="greenhouse",
        source_id="1",
        company="Razorpay",
        title="Senior Backend Engineer",
        url="https://example.com/1",
        location="Bengaluru",
        posted_at="2026-07-20",
        jd_text="Kafka and Kubernetes at scale",
    )
    base.update(kw)
    return Job(**base)


def test_insert_then_read_back(conn):
    job_id = db.upsert_job(conn, job())
    rows = db.unscored_jobs(conn)
    assert len(rows) == 1
    assert rows[0]["id"] == job_id
    assert rows[0]["company"] == "Razorpay"


def test_reinsert_same_content_is_idempotent(conn):
    first = db.upsert_job(conn, job())
    second = db.upsert_job(conn, job())
    assert first == second
    assert len(db.unscored_jobs(conn)) == 1


def test_first_seen_at_survives_update(conn):
    db.upsert_job(conn, job())
    original = conn.execute("SELECT first_seen_at FROM jobs").fetchone()[0]
    db.upsert_job(conn, job(title="Staff Backend Engineer"))
    assert conn.execute("SELECT first_seen_at FROM jobs").fetchone()[0] == original


def test_changed_content_clears_existing_score(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    assert db.unscored_jobs(conn) == []
    db.upsert_job(conn, job(jd_text="Completely different role"))
    assert len(db.unscored_jobs(conn)) == 1


def test_unchanged_content_keeps_score(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    db.upsert_job(conn, job())
    assert db.unscored_jobs(conn) == []


def test_ranked_orders_by_score_desc(conn):
    low = db.upsert_job(conn, job(source_id="1", url="https://example.com/1"))
    high = db.upsert_job(conn, job(source_id="2", url="https://example.com/2"))
    db.save_score(conn, Score(low, 40, "meh", [], [], "m"))
    db.save_score(conn, Score(high, 95, "yes", [], [], "m"))
    scores = [r["score"] for r in db.ranked(conn)]
    assert scores == [95, 40]


def test_ranked_decodes_json_lists(conn):
    job_id = db.upsert_job(conn, job())
    db.save_score(conn, Score(job_id, 80, "ok", ["Java", "Kafka"], ["Go"], "m"))
    row = db.ranked(conn)[0]
    assert row["matches"] == ["Java", "Kafka"]
    assert row["gaps"] == ["Go"]


def test_timestamps_and_day_arithmetic_share_one_clock():
    """Regression: now() returned UTC while decisions.py computed the follow-up
    nudge and the due-today query from date.today(), which is local. In IST the
    two disagree for the first 5.5 hours of every day, so a job marked applied
    at 02:00 IST recorded yesterday and then got an eight-day nudge."""
    assert db.now().startswith(db.today().isoformat())


def test_timestamps_keep_their_offset():
    """Local time is only unambiguous if the offset travels with it."""
    from datetime import datetime
    stamp = datetime.fromisoformat(db.now())
    assert stamp.utcoffset() is not None
