from datetime import date, timedelta

import pytest

from pilot import db, decisions
from pilot.models import Job, Score


def make(conn, **kw):
    base = dict(source="greenhouse", source_id="1", company="Razorpay",
                title="Senior Backend Engineer", url="https://x/1",
                location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")
    base.update(kw)
    return db.upsert_job(conn, Job(**base))


def scored(conn, job_id, value):
    db.save_score(conn, Score(job_id=job_id, score=value, verdict="v",
                              matches=["m"], gaps=[], model="test"))


@pytest.fixture
def conn(tmp_path):
    return db.connect(tmp_path / "t.db")


def test_absent_row_reads_as_new(conn):
    job_id = make(conn)
    assert decisions.status_of(conn, job_id) == "new"
    assert decisions.get(conn, job_id) is None


def test_set_status_persists_and_is_idempotent(conn):
    job_id = make(conn)
    decisions.set_status(conn, job_id, "approved")
    decisions.set_status(conn, job_id, "approved", note="ping recruiter")
    row = decisions.get(conn, job_id)
    assert row["status"] == "approved"
    assert row["note"] == "ping recruiter"


def test_unknown_status_rejected(conn):
    job_id = make(conn)
    with pytest.raises(ValueError):
        decisions.set_status(conn, job_id, "maybe")


def test_applied_stamps_date_and_seven_day_nudge(conn):
    job_id = make(conn)
    row = decisions.set_status(conn, job_id, "applied")
    assert row["applied_at"].startswith(date.today().isoformat())
    assert row["next_action_at"] == (date.today() + timedelta(days=7)).isoformat()


def test_applied_at_survives_later_transitions(conn):
    job_id = make(conn)
    first = decisions.set_status(conn, job_id, "applied")
    later = decisions.set_status(conn, job_id, "interviewing")
    assert later["applied_at"] == first["applied_at"]


def test_explicit_next_action_wins(conn):
    job_id = make(conn)
    row = decisions.set_status(conn, job_id, "applied", next_action_at="2026-08-01")
    assert row["next_action_at"] == "2026-08-01"


def test_review_queue_holds_undecided_above_threshold(conn):
    high = make(conn, source_id="1")
    low = make(conn, source_id="2", company="Beta")
    done = make(conn, source_id="3", company="Gamma")
    scored(conn, high, 80)
    scored(conn, low, 40)
    scored(conn, done, 90)
    decisions.set_status(conn, done, "skipped")
    assert [r["id"] for r in decisions.review_queue(conn, 65)] == [high]


def test_below_threshold_excludes_decided(conn):
    low = make(conn, source_id="1")
    dismissed = make(conn, source_id="2", company="Beta")
    scored(conn, low, 40)
    scored(conn, dismissed, 30)
    decisions.set_status(conn, dismissed, "skipped")
    assert [r["id"] for r in decisions.below_threshold(conn, 65)] == [low]


def test_pipeline_holds_active_statuses_only(conn):
    approved = make(conn, source_id="1")
    skipped = make(conn, source_id="2", company="Beta")
    scored(conn, approved, 80)
    scored(conn, skipped, 80)
    decisions.set_status(conn, approved, "approved")
    decisions.set_status(conn, skipped, "skipped")
    rows = decisions.pipeline(conn)
    assert [r["id"] for r in rows] == [approved]
    assert rows[0]["status"] == "approved"


def test_nudges_are_due_dates_today_or_earlier(conn):
    due = make(conn, source_id="1")
    later = make(conn, source_id="2", company="Beta")
    scored(conn, due, 80)
    scored(conn, later, 80)
    decisions.set_status(conn, due, "applied", next_action_at="2026-07-01")
    decisions.set_status(conn, later, "applied", next_action_at="2099-01-01")
    assert [r["id"] for r in decisions.nudges(conn, date(2026, 7, 26))] == [due]


def test_recent_examples_are_newest_first_and_capped(conn):
    for n in range(5):
        job_id = make(conn, source_id=str(n), company=f"C{n}")
        scored(conn, job_id, 80)
        decisions.set_status(conn, job_id, "approved" if n % 2 else "skipped")
    rows = decisions.recent_examples(conn, limit=3)
    assert len(rows) == 3
    assert [r["company"] for r in rows] == ["C4", "C3", "C2"]


def test_recent_examples_ignore_pipeline_states(conn):
    job_id = make(conn)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "interviewing")
    assert decisions.recent_examples(conn) == []


def test_counts_summarise_the_funnel(conn):
    review = make(conn, source_id="1")
    applied = make(conn, source_id="2", company="Beta")
    scored(conn, review, 80)
    scored(conn, applied, 80)
    decisions.set_status(conn, applied, "applied", next_action_at="2026-07-01")
    got = decisions.counts(conn, 65)
    assert got["review"] == 1
    assert got["applied"] == 1
    assert got["nudge"] == 1


def test_by_status_filters_to_the_asked_for_statuses(conn):
    approved = make(conn, source_id="1")
    applied = make(conn, source_id="2", company="Beta")
    skipped = make(conn, source_id="3", company="Gamma")
    for job_id in (approved, applied, skipped):
        scored(conn, job_id, 80)
    decisions.set_status(conn, approved, "approved")
    decisions.set_status(conn, applied, "applied")
    decisions.set_status(conn, skipped, "skipped")

    assert [r["id"] for r in decisions.by_status(conn, ("approved",))] == [approved]
    assert [r["id"] for r in decisions.by_status(conn, ("skipped",))] == [skipped]
    got = {r["id"] for r in decisions.by_status(conn, ("approved", "applied"))}
    assert got == {approved, applied}


def test_by_status_returns_nothing_for_an_empty_status_set(conn):
    job_id = make(conn)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "approved")
    assert decisions.by_status(conn, ()) == []


def test_by_status_carries_score_and_decision_fields(conn):
    job_id = make(conn)
    scored(conn, job_id, 88)
    decisions.set_status(conn, job_id, "applied", note="referral")
    row = decisions.by_status(conn, ("applied",))[0]
    assert row["score"] == 88
    assert row["status"] == "applied"
    assert row["note"] == "referral"
    assert row["matches"] == ["m"]


def test_decision_survives_a_jd_change_and_rescore(conn):
    job = Job(source="greenhouse", source_id="1", company="Razorpay",
              title="Senior Backend Engineer", url="https://x/1",
              location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")
    job_id = db.upsert_job(conn, job)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "applied")

    job.jd_text = "Kafka and Kubernetes, now with a typo fixed"
    assert db.upsert_job(conn, job) == job_id

    assert db.unscored_jobs(conn)
    assert decisions.status_of(conn, job_id) == "applied"


def test_applied_date_and_nudge_are_measured_from_the_same_day(conn):
    row = decisions.set_status(conn, make(conn), "applied")
    applied = date.fromisoformat(row["applied_at"][:10])
    nudge = date.fromisoformat(row["next_action_at"])
    assert (nudge - applied).days == decisions.NUDGE_DAYS


def test_reset_all_clears_every_status_and_reports_what_went(conn):
    # Distinct source_ids: make() upserts on (source, source_id), so reusing the
    # default would return one job three times.
    a = make(conn, source_id="a")
    b = make(conn, source_id="b")
    c = make(conn, source_id="c")
    decisions.set_status(conn, a, "approved")
    decisions.set_status(conn, b, "applied")
    decisions.set_status(conn, c, "skipped")
    cleared = decisions.reset_all(conn)
    assert cleared == {"approved": 1, "applied": 1, "skipped": 1}
    assert conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0] == 0


def test_reset_all_on_a_clean_slate_is_not_an_error(conn):
    assert decisions.reset_all(conn) == {}


def test_reset_keeps_the_scores(conn):
    """Resetting your decisions must not throw away work that cost model calls."""
    job_id = make(conn)
    scored(conn, job_id, 80)
    decisions.set_status(conn, job_id, "approved")
    decisions.reset_all(conn)
    assert conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1


def test_review_queue_is_newest_first_by_default(conn, monkeypatch):
    monkeypatch.delenv("PILOT_SORT", raising=False)
    assert decisions.queue_order() == decisions.ORDER_BY_DATE
    # Undated postings must sink, not float: SQLite sorts NULLs first otherwise.
    assert decisions.queue_order().startswith("j.posted_at IS NULL")


def test_review_queue_order_is_switchable(conn, monkeypatch):
    monkeypatch.setenv("PILOT_SORT", "score")
    assert decisions.queue_order() == decisions.ORDER_BY_SCORE
    monkeypatch.setenv("PILOT_SORT", "date")
    assert decisions.queue_order() == decisions.ORDER_BY_DATE
