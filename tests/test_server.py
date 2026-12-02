import io
import json

import pytest

from pilot import db, decisions, server
from pilot.models import Job, Score


class Call:
    def __init__(self, handler_cls, method, path, body=None, headers=None):
        self.cls = handler_cls
        self.method = method
        self.path = path
        self.body = json.dumps(body).encode() if body is not None else b""
        self.headers = headers or {}
        self.status = None
        self.sent = b""

    def run(self):
        handler = self.cls.__new__(self.cls)
        handler.path = self.path
        handler.command = self.method
        handler.headers = {"Content-Length": str(len(self.body)), **self.headers}
        handler.rfile = io.BytesIO(self.body)
        handler.reply = self._reply
        getattr(handler, f"do_{self.method}")()
        return self.status, self.sent

    def _reply(self, status, payload, content_type="application/json"):
        self.status = status
        self.sent = payload if isinstance(payload, bytes) else str(payload).encode()


JSON_HEADERS = {"Content-Type": "application/json"}


@pytest.fixture
def ctx(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    job_id = db.upsert_job(conn, Job(
        source="greenhouse", source_id="1", company="Razorpay",
        title="Senior Backend Engineer", url="https://x/1", location="Bengaluru",
        posted_at="2026-07-20", jd_text="Kafka at real scale"))
    db.save_score(conn, Score(job_id=job_id, score=88, verdict="v",
                              matches=["Kafka"], gaps=[], model="test"))
    return conn, job_id, server.build_handler(conn, 65, 8765)


def decide(handler, body, headers=JSON_HEADERS):
    return Call(handler, "POST", "/decide", body, headers).run()


def test_root_returns_the_page(ctx):
    _, _, handler = ctx
    status, body = Call(handler, "GET", "/").run()
    assert status == 200
    assert b"JobSearchPilot" in body
    assert b"Razorpay" in body


def test_root_accepts_a_view_query(ctx):
    _, _, handler = ctx
    status, body = Call(handler, "GET", "/?view=review").run()
    assert status == 200
    assert b'id="review"' in body
    assert b'id="pipeline"' not in body


def test_approved_view_shows_only_approved(ctx):
    conn, job_id, handler = ctx
    decisions.set_status(conn, job_id, "approved")
    status, body = Call(handler, "GET", "/?view=approved").run()
    assert status == 200
    assert b"Razorpay" in body
    assert b'id="review"' not in body


def test_approved_view_is_empty_before_any_approval(ctx):
    _, _, handler = ctx
    status, body = Call(handler, "GET", "/?view=approved").run()
    assert status == 200
    assert b"Razorpay" not in body


def test_skipped_view_shows_skipped(ctx):
    conn, job_id, handler = ctx
    decisions.set_status(conn, job_id, "skipped")
    _, body = Call(handler, "GET", "/?view=skipped").run()
    assert b"Razorpay" in body


def test_unknown_view_falls_back_to_everything(ctx):
    _, _, handler = ctx
    _, body = Call(handler, "GET", "/?view=nonsense").run()
    assert b'id="review"' in body
    assert b'id="pipeline"' in body


def test_view_helper_maps_names_to_rows(ctx):
    conn, job_id, handler = ctx
    decisions.set_status(conn, job_id, "applied")
    assert len(server.view_sections(conn, 65, "applied")["pipeline"]) == 1
    assert server.view_sections(conn, 65, "approved")["pipeline"] == []


def test_decide_persists_and_returns_counts(ctx):
    conn, job_id, handler = ctx
    status, body = decide(handler, {"job_id": job_id, "status": "approved"})
    assert status == 200
    data = json.loads(body)
    assert data["counts"]["approved"] == 1
    assert "to review" in data["line"]
    assert decisions.status_of(conn, job_id) == "approved"


def test_decide_carries_note_and_next_action(ctx):
    conn, job_id, handler = ctx
    decide(handler, {"job_id": job_id, "status": "applied",
                     "note": "referral via Anil", "next_action_at": "2026-08-05"})
    row = decisions.get(conn, job_id)
    assert row["note"] == "referral via Anil"
    assert row["next_action_at"] == "2026-08-05"


def test_decide_rejects_unknown_status(ctx):
    _, job_id, handler = ctx
    assert decide(handler, {"job_id": job_id, "status": "maybe"})[0] == 400


def test_decide_rejects_missing_job_id(ctx):
    _, _, handler = ctx
    assert decide(handler, {"status": "approved"})[0] == 404


def test_decide_rejects_unknown_job(ctx):
    _, _, handler = ctx
    assert decide(handler, {"job_id": 9999, "status": "approved"})[0] == 404


def test_decide_requires_json_content_type(ctx):
    _, job_id, handler = ctx
    status, _ = decide(handler, {"job_id": job_id, "status": "approved"},
                       {"Content-Type": "text/plain"})
    assert status == 403


def test_decide_rejects_a_foreign_origin(ctx):
    _, job_id, handler = ctx
    status, _ = decide(handler, {"job_id": job_id, "status": "approved"},
                       {**JSON_HEADERS, "Origin": "https://evil.example"})
    assert status == 403


def test_decide_allows_a_localhost_origin(ctx):
    _, job_id, handler = ctx
    status, _ = decide(handler, {"job_id": job_id, "status": "approved"},
                       {**JSON_HEADERS, "Origin": "http://localhost:8765"})
    assert status == 200


def test_decide_allows_a_missing_origin(ctx):
    _, job_id, handler = ctx
    assert decide(handler, {"job_id": job_id, "status": "approved"})[0] == 200


def test_decide_rejects_malformed_json(ctx):
    _, _, handler = ctx
    call = Call(handler, "POST", "/decide", None, JSON_HEADERS)
    call.body = b"{not json"
    call.headers["Content-Length"] = str(len(call.body))
    assert call.run()[0] == 400


def test_jd_route_returns_stored_text(ctx):
    _, job_id, handler = ctx
    status, body = Call(handler, "GET", f"/jd/{job_id}").run()
    assert status == 200
    assert "Kafka at real scale" in json.loads(body)["jd_text"]


def test_jd_route_404s_on_unknown_job(ctx):
    _, _, handler = ctx
    assert Call(handler, "GET", "/jd/9999").run()[0] == 404
    assert Call(handler, "GET", "/jd/abc").run()[0] == 404


def test_unknown_routes_404(ctx):
    _, _, handler = ctx
    assert Call(handler, "GET", "/nope").run()[0] == 404
    assert Call(handler, "POST", "/nope", {}, JSON_HEADERS).run()[0] == 404


def test_handler_errors_become_500(ctx, monkeypatch):
    _, _, handler = ctx
    monkeypatch.setattr(server.decisions, "review_queue",
                        lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    status, body = Call(handler, "GET", "/").run()
    assert status == 500
    assert "boom" in json.loads(body)["error"]


def test_origin_ok():
    assert server.origin_ok(None, 8765)
    assert server.origin_ok("", 8765)
    assert server.origin_ok("http://localhost:8765", 8765)
    assert server.origin_ok("http://127.0.0.1:8765", 8765)
    assert not server.origin_ok("http://localhost:9999", 8765)
    assert not server.origin_ok("https://evil.example", 8765)


def test_serve_reports_an_unavailable_port(monkeypatch):
    def boom(*a, **k):
        raise OSError("address in use")

    monkeypatch.setattr(server, "ThreadingHTTPServer", boom)
    with pytest.raises(SystemExit, match="8765"):
        server.serve(None, 65, port=8765, open_browser=False)


# --- extension API -----------------------------------------------------------

def test_api_refuses_without_the_token_and_from_web_pages(monkeypatch):
    monkeypatch.setenv("PILOT_EXTENSION_TOKEN", "secret-token")
    assert server.api_problem({})[0] == 401
    assert server.api_problem({"X-Pilot-Token": "wrong"})[0] == 401
    assert server.api_problem({"X-Pilot-Token": "secret-token", "Origin": "https://evil.example"})[0] == 403
    assert server.api_problem({"X-Pilot-Token": "secret-token", "Origin": "chrome-extension://abc"}) is None
    assert server.api_problem({"X-Pilot-Token": "secret-token"}) is None


def test_api_is_off_until_a_token_exists(monkeypatch):
    monkeypatch.delenv("PILOT_EXTENSION_TOKEN", raising=False)
    assert server.api_problem({"X-Pilot-Token": ""})[0] == 503


def test_form_urls_map_to_stored_jobs(tmp_path):
    from pilot import db
    conn = db.connect(tmp_path / "t.db")
    for source, source_id, url in [
            ("greenhouse", "5267221007", "https://job-boards.greenhouse.io/zscaler/jobs/5267221007"),
            ("lever", "9b8d4eaa-cd29-4aec-8dcc-a33fd78d5657", "https://jobs.lever.co/fampay/9b8d4eaa-cd29-4aec-8dcc-a33fd78d5657"),
            ("workday", "x1", "https://target.wd5.myworkdayjobs.com/targetcareers/job/Bangalore/Lead_R1")]:
        conn.execute("INSERT INTO jobs (source, source_id, company, title, url, content_hash, fetched_at,"
                     " first_seen_at) VALUES (?,?,?,?,?,?,?,?)", (source, source_id, "C", "T", url, "h", "t", "t"))
    conn.commit()
    assert server.match_job(conn, "https://job-boards.greenhouse.io/embed/job_app?for=zscaler&token=5267221007")["source"] == "greenhouse"
    assert server.match_job(conn, "https://databricks.com/careers?gh_jid=5267221007")["source"] == "greenhouse"
    assert server.match_job(conn, "https://jobs.lever.co/fampay/9b8d4eaa-cd29-4aec-8dcc-a33fd78d5657/apply")["source"] == "lever"
    assert server.match_job(conn, "https://target.wd5.myworkdayjobs.com/targetcareers/job/Bangalore/Lead_R1/apply/applyManually")["source"] == "workday"
    assert server.match_job(conn, "https://example.com/careers") is None
