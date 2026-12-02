from datetime import date, timedelta

import pytest

from pilot import cli, db, decisions
from pilot.models import Job, Score


def test_load_companies_rejects_unknown_ats(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: X, ats: taleo, token: x}\n")
    with pytest.raises(ValueError, match="taleo"):
        cli.load_companies(path)


def test_load_companies_accepts_workday(tmp_path):
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: NVIDIA, ats: workday, "
                    "token: 'nvidia.wd5/NVIDIAExternalCareerSite'}\n")
    assert cli.load_companies(path)[0]["ats"] == "workday"


def test_load_companies_rejects_a_malformed_workday_token(tmp_path):
    """A workday token needs tenant, pod and site. Catch it at config-load time
    rather than as a stack trace in the middle of a fetch run."""
    path = tmp_path / "companies.yaml"
    path.write_text("- {name: NVIDIA, ats: workday, token: nvidia}\n")
    with pytest.raises(ValueError, match="workday token"):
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
    # Relative to today, not a hardcoded date: filter.is_fresh drops anything
    # older than 21 days, so a literal date silently turns this into a test that
    # asserts nothing once it ages past the window.
    recent = (date.today() - timedelta(days=2)).isoformat()
    keep = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1",
        location="Bengaluru", posted_at=recent, jd_text="Kafka at scale"))
    drop = db.upsert_job(conn, Job(
        source="greenhouse", source_id="2", company="Postman",
        title="Staff Platform Engineer", url="https://x/2",
        location="Bengaluru", posted_at=recent, jd_text="Kafka at scale"))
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


def test_interleave_never_puts_two_workday_boards_together():
    """companies.yaml is stored sorted by ats, which ran all 48 Workday boards
    back to back. Workday throttles per host and clears over minutes, so that
    ordering alone cost 29 of 48 boards to 429 in one real run."""
    companies = ([{"name": f"w{i}", "ats": "workday"} for i in range(5)]
                 + [{"name": f"g{i}", "ats": "greenhouse"} for i in range(20)])
    order = [r["ats"] for r in cli.interleave(companies)]
    pairs = list(zip(order, order[1:]))
    assert ("workday", "workday") not in pairs


def test_interleave_keeps_every_board_exactly_once():
    companies = ([{"name": f"w{i}", "ats": "workday"} for i in range(7)]
                 + [{"name": f"g{i}", "ats": "greenhouse"} for i in range(11)]
                 + [{"name": f"a{i}", "ats": "ashby"} for i in range(3)])
    out = cli.interleave(companies)
    assert sorted(r["name"] for r in out) == sorted(r["name"] for r in companies)


def test_interleave_spaces_the_scarcest_ats_widest():
    """The rare slow family should get the most room between its calls."""
    companies = ([{"name": f"w{i}", "ats": "workday"} for i in range(2)]
                 + [{"name": f"g{i}", "ats": "greenhouse"} for i in range(10)])
    order = [r["ats"] for r in cli.interleave(companies)]
    gap = order.index("workday", order.index("workday") + 1) - order.index("workday")
    assert gap >= 2


# --- coverage gap: aggregators as a discovery feed -------------------------

def _job(conn, company, source="linkedin", sid=None):
    return db.upsert_job(conn, Job(
        source=source, source_id=sid or f"{source}-{company}", company=company,
        title="Senior Backend Engineer", url="https://x",
        location="Bengaluru", posted_at=date.today().isoformat(), jd_text="Kafka"))


def test_coverage_gap_lists_aggregator_companies_with_no_ats_token(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    _job(conn, "Razorpay")
    _job(conn, "Nasuni")
    _job(conn, "Blue Yonder", source="instahyre")
    companies = [{"name": "Razorpay", "ats": "greenhouse", "token": "razorpay"}]
    names = {g["company"] for g in cli.coverage_gap(conn, companies)}
    assert names == {"Nasuni", "Blue Yonder"}


def test_coverage_gap_ignores_ats_board_jobs(tmp_path):
    """Only the aggregators are a discovery signal; a greenhouse job is by
    definition from a board we already read."""
    conn = db.connect(tmp_path / "t.db")
    _job(conn, "Stripe", source="greenhouse")
    assert cli.coverage_gap(conn, []) == []


def test_coverage_gap_excludes_services_and_staffing_firms(tmp_path):
    """Those are filtered out of the funnel on purpose, so suggesting we add a
    token for them would be noise."""
    conn = db.connect(tmp_path / "t.db")
    _job(conn, "Infosys")
    _job(conn, "Nasuni")
    assert {g["company"] for g in cli.coverage_gap(conn, [])} == {"Nasuni"}


def test_coverage_gap_matches_company_names_loosely(tmp_path):
    """'Nasuni Corporation' in a posting is the same board as 'Nasuni'."""
    conn = db.connect(tmp_path / "t.db")
    _job(conn, "Nasuni Technologies")
    companies = [{"name": "Nasuni", "ats": "greenhouse", "token": "nasuni"}]
    assert cli.coverage_gap(conn, companies) == []


def test_ready_answers_come_from_the_applicant_facts():
    facts = {"work": {"total_years": 7, "notice_period_days": 30},
             "compensation": {"current_lpa": 43, "expected_lpa_min": 45, "expected_lpa_max": 50},
             "location": {"base_city": "Bengaluru", "willing_to_relocate": False},
             "authorization": {"needs_sponsorship_in_india": False}}
    answers = dict(cli.ready_answers(facts))
    assert answers == {"Total experience": "7 years", "Current CTC": "43 LPA",
                       "Expected CTC": "45-50 LPA", "Notice period": "30 days",
                       "Location": "Bengaluru", "Willing to relocate": "No",
                       "Needs visa sponsorship": "No"}


def test_login_refuses_while_the_pilot_chrome_is_open(monkeypatch):
    from pilot import chrome
    opened = []
    monkeypatch.setattr(chrome, "in_use", lambda *a: True)
    monkeypatch.setattr(chrome, "open_for_login", lambda *a: opened.append(1))
    assert cli.cmd_login(log=lambda *a: None) == 1 and opened == []


def test_the_login_window_shares_playwrights_cookie_key():
    from pilot import chrome
    command = chrome.login_command(["https://a"], profile="/p", chrome="/c")
    assert command[0] == "/c" and "--user-data-dir=/p" in command
    assert "--use-mock-keychain" in command          # else the 9:00 run cannot read the logins
    assert command[-1] == "https://a"


def _http_error(status):
    import httpx
    request = httpx.Request("POST", "https://visa.wd5.myworkdayjobs.com/wday/cxs/visa/visa/jobs")
    return httpx.HTTPStatusError(str(status), request=request,
                                 response=httpx.Response(status, request=request))


def test_a_board_that_answered_429_is_tried_once_more_at_the_end(monkeypatch):
    """13 of 48 Workday boards were lost to 429 on 2026-11-30: busy, not broken."""
    conn = db.connect(":memory:")
    good = Job(source="workday", source_id="1", company="Visa", title="Senior Backend Engineer",
               url="https://example.com/1", location="Bengaluru", posted_at="2026-11-20",
               jd_text="Kafka")
    calls = []

    def throttled_once(token, company):
        calls.append(token)
        if len(calls) == 1:
            raise _http_error(429)
        return [good]

    monkeypatch.setitem(cli.sources.ATS, "workday", throttled_once)
    waits, lines = [], []
    added = cli.cmd_fetch(conn, [{"name": "Visa", "ats": "workday", "token": "visa.wd5/visa"}],
                          use_sites=False, log=lines.append, sleep=waits.append)
    assert added == 1
    assert calls == ["visa.wd5/visa", "visa.wd5/visa"]
    assert cli.RETRY_COOLDOWN in waits
    assert not any("HTTPStatusError" in line for line in lines)


def test_a_missing_board_is_not_retried(monkeypatch):
    conn = db.connect(":memory:")
    calls = []

    def gone(token, company):
        calls.append(token)
        raise _http_error(404)

    monkeypatch.setitem(cli.sources.ATS, "greenhouse", gone)
    lines = []
    cli.cmd_fetch(conn, [{"name": "Old", "ats": "greenhouse", "token": "old"}],
                  use_sites=False, log=lines.append, sleep=lambda s: None)
    assert calls == ["old"]
    assert any("Old (greenhouse): HTTPStatusError" in line for line in lines)
