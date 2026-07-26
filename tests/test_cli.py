import pytest

from pilot import cli, db, decisions
from pilot.models import Job, Score


def test_load_companies_rejects_unknown_ats(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: X, ats: workday, token: x}\n")
    with pytest.raises(ValueError, match="workday"):
        cli.load_companies(path)


def test_load_companies_returns_valid_rows(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: Razorpay, ats: greenhouse, token: rzp}\n")
    assert cli.load_companies(path) == [
        {"name": "Razorpay", "ats": "greenhouse", "token": "rzp"}
    ]


def test_render_keeps_previous_page_when_database_is_empty(tmp_path):
    conn = db.connect(":memory:")
    target = tmp_path / "index.html"
    target.write_text("<p>yesterday</p>")
    cli.cmd_render(conn, target, min_score=65, log=lambda *a: None)
    assert target.read_text() == "<p>yesterday</p>"


def test_render_writes_page_when_scores_exist(tmp_path):
    conn = db.connect(":memory:")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://example.com/1",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka",
    ))
    db.save_score(conn, Score(job_id, 90, "great", ["Kafka"], [], "m"))
    target = tmp_path / "index.html"
    cli.cmd_render(conn, target, min_score=65, log=lambda *a: None)
    assert "Razorpay" in target.read_text()


def test_fetch_survives_a_failing_source(monkeypatch):
    conn = db.connect(":memory:")
    good = Job(source="greenhouse", source_id="1", company="Razorpay",
               title="Senior Backend Engineer", url="https://example.com/1",
               location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka")

    def flaky(token, company):
        if token == "boom":
            raise RuntimeError("board is down")
        return [good]

    monkeypatch.setitem(cli.sources.ATS, "greenhouse", flaky)
    companies = [
        {"name": "Broken", "ats": "greenhouse", "token": "boom"},
        {"name": "Razorpay", "ats": "greenhouse", "token": "rzp"},
    ]
    added = cli.cmd_fetch(conn, companies, use_sites=False, log=lambda *a: None)
    assert added == 1


def test_score_skips_dismissed_jobs(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "t.db")
    keep = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka at scale"))
    drop = db.upsert_job(conn, Job(
        source="greenhouse", source_id="2", company="Postman",
        title="Staff Platform Engineer", url="https://x/2",
        location="Bengaluru", posted_at="2026-07-20", jd_text="Kafka at scale"))
    decisions.set_status(conn, drop, "skipped")

    seen = {}

    def fake_score_all(c, rows, log=None):
        seen["ids"] = [r["id"] for r in rows]
        return 0

    monkeypatch.setattr(cli.scorer, "score_all", fake_score_all)
    cli.cmd_score(conn, log=lambda *a: None)
    assert seen["ids"] == [keep]


def test_summary_reads_like_a_notification():
    text = cli.summary({"new_today": 9, "review": 12, "nudge": 2,
                        "applied": 3, "approved": 5})
    assert "12 to review" in text
    assert "9 new" in text
    assert "2 need a nudge" in text


def test_summary_omits_empty_parts():
    text = cli.summary({"new_today": 0, "review": 4, "nudge": 0})
    assert text == "4 to review"


def test_render_writes_the_pipeline_section_without_buttons(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1", location="Bengaluru",
        posted_at="2026-07-20", jd_text="Kafka"))
    db.save_score(conn, Score(job_id, 88, "v", ["Kafka"], [], "t"))
    decisions.set_status(conn, job_id, "applied")
    target = tmp_path / "index.html"
    cli.cmd_render(conn, target=target, min_score=65, log=lambda *a: None)
    html = target.read_text()
    assert "Razorpay" in html
    assert "Pipeline (1)" in html
    assert 'data-action="approved"' not in html


def test_notify_stays_quiet_with_nothing_to_do(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "t.db")
    sent = []
    monkeypatch.setattr(cli.notify, "send", lambda t, m: sent.append(m) or True)
    assert cli.maybe_notify(conn, 65, log=lambda *a: None) is False
    assert sent == []


def test_notify_fires_when_there_is_a_queue(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "t.db")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1", location="Bengaluru",
        posted_at="2026-07-20", jd_text="Kafka"))
    db.save_score(conn, Score(job_id, 88, "v", ["Kafka"], [], "t"))
    sent = []
    monkeypatch.setattr(cli.notify, "send", lambda t, m: sent.append(m) or True)
    cli.maybe_notify(conn, 65, log=lambda *a: None)
    assert "1 to review" in sent[0]


def test_serve_command_passes_the_port_through(monkeypatch):
    conn = db.connect(":memory:")
    seen = {}
    monkeypatch.setattr(cli.server, "serve",
                        lambda c, m, port, open_browser: seen.update(port=port))
    cli.cmd_serve(conn, 65, port=9001, open_browser=False)
    assert seen["port"] == 9001


def test_serve_command_defaults_to_the_env_port(monkeypatch):
    conn = db.connect(":memory:")
    monkeypatch.setenv("PILOT_PORT", "9100")
    seen = {}
    monkeypatch.setattr(cli.server, "serve",
                        lambda c, m, port, open_browser: seen.update(port=port))
    cli.cmd_serve(conn, 65, open_browser=False)
    assert seen["port"] == 9100
