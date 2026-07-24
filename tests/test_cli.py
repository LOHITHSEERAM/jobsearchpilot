import pytest

from pilot import cli, db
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
    added = cli.cmd_fetch(conn, companies, use_browser=False, log=lambda *a: None)
    assert added == 1
