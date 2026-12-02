"""The Gmail MCP code reader and the security-code step of a live submission."""
import json
import time

import httpx
import pytest

from pilot import apply, db, gmail, inbox
from pilot.ats import common


@pytest.fixture
def token(tmp_path, monkeypatch):
    path = tmp_path / "gmail-token.json"
    path.write_text(json.dumps({"access_token": "live", "refresh_token": "r1",
                                "expires_at": time.time() + 3600}))
    monkeypatch.setenv("PILOT_GMAIL_CLIENT_ID", "cid")
    monkeypatch.setenv("PILOT_GMAIL_CLIENT_SECRET", "secret")
    return path


def mcp_reply(result):
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})


def test_only_read_tools_can_be_called(token):
    for tool in ("send_message", "trash_thread", "create_filter", "forward", "label_message"):
        with pytest.raises(gmail.GmailError, match="only reads"):
            gmail.call(tool, {}, token_path=token)


def test_call_sends_a_bearer_jsonrpc_tools_call_and_reads_structured_content(token):
    seen = []

    def handler(request):
        seen.append(request)
        return mcp_reply({"structuredContent": {"threads": [{"id": "t1"}]}, "content": []})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert gmail.call("search_threads", {"query": "x"}, http, token) == {"threads": [{"id": "t1"}]}
    body = json.loads(seen[0].content)
    assert seen[0].headers["Authorization"] == "Bearer live"
    assert body["method"] == "tools/call" and body["params"]["name"] == "search_threads"


def test_an_expired_token_is_refreshed_and_saved(token):
    stale = json.loads(token.read_text()) | {"expires_at": 0}
    token.write_text(json.dumps(stale))

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            assert b"grant_type=refresh_token" in request.content
            return httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600})
        assert request.headers["Authorization"] == "Bearer fresh"
        return mcp_reply({"content": [{"type": "text", "text": "{\"threads\": []}"}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert gmail.call("search_threads", {}, http, token) == {"threads": []}
    assert json.loads(token.read_text())["access_token"] == "fresh"


def test_a_401_forces_one_refresh_then_retries(token):
    calls = {"mcp": 0}

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            return httpx.Response(200, json={"access_token": "second", "expires_in": 3600})
        calls["mcp"] += 1
        if calls["mcp"] == 1:
            return httpx.Response(401)
        return mcp_reply({"structuredContent": {"ok": True}})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert gmail.call("get_thread", {"threadId": "t"}, http, token) == {"ok": True}


def gh_mail(subject, code, sent):
    import base64
    html = (f"<p>Copy and paste this code into the security code field on your application: {code}</p>"
            "<p>After you enter the code, resubmit your application.</p>")
    return {"internalDate": str(int(sent * 1000)), "payload": {
        "headers": [{"name": "Subject", "value": subject}], "mimeType": "multipart/alternative",
        "parts": [{"mimeType": "text/html", "body": {"data": base64.urlsafe_b64encode(html.encode()).decode()}}]}}


def test_latest_code_reads_the_newest_greenhouse_code_for_this_company(token):
    now = time.time()
    mails = {"a": gh_mail("Security code for your application to Okta", "11112222", now - 30),
             "b": gh_mail("Security code for your application to Zscaler", "01586142", now - 40),
             "c": gh_mail("Security code for your application to Zscaler", "99990000", now - 5000)}

    def handler(request):
        if request.url.path.endswith("/messages"):
            assert "greenhouse-mail.io" in request.url.params["q"] and "after:" in request.url.params["q"]
            return httpx.Response(200, json={"messages": [{"id": k} for k in mails]})
        return httpx.Response(200, json=mails[request.url.path.rsplit("/", 1)[1]])

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert gmail.latest_code(now - 120, company="Zscaler", http=http, token_path=token) == "01586142"
    assert gmail.latest_code(now - 120, company="Okta", http=http, token_path=token) == "11112222"


def test_real_greenhouse_wording_with_an_all_digit_code():
    body = ("Copy and paste this code into the security code field on your application: 01586142 "
            "After you enter the code, resubmit your application.")
    assert inbox.extract_code(body) == "01586142"


def test_message_dates_in_every_shape_the_server_may_use():
    assert gmail._when("2026-11-27T08:13:07Z") == pytest.approx(1795767187.0)
    assert gmail._when("Fri, 27 Nov 2026 13:43:07 +0530") == pytest.approx(1795767187.0)
    assert gmail._when("1795767187000") == pytest.approx(1795767187.0)
    assert gmail._when(None) is None


def test_consent_asks_for_read_only_gmail_with_pkce():
    verifier, challenge = gmail.pkce_pair()
    url = gmail.consent_url("cid", "http://127.0.0.1:5555/", challenge, "st")
    assert "gmail.readonly" in url and "access_type=offline" in url and "code_challenge_method=S256" in url
    assert "mail.google.com" not in url.split("scope=")[1].split("&")[0]


def test_wait_for_code_prefers_the_gmail_connector(monkeypatch):
    monkeypatch.setattr(gmail, "configured", lambda token_path=None: True)
    monkeypatch.setattr(gmail, "latest_code", lambda since, company=None: "Gm4ilC0d")
    assert inbox.wait_for_code(since=0, timeout=5, sleep=lambda s: None) == "Gm4ilC0d"


def test_wait_for_code_gives_up_when_every_reader_fails(monkeypatch):
    monkeypatch.setattr(gmail, "configured", lambda token_path=None: True)

    def broken(since, company=None):
        raise gmail.GmailError("refresh failed")

    monkeypatch.setattr(gmail, "latest_code", broken)
    monkeypatch.delenv("PILOT_IMAP_USER", raising=False)
    assert inbox.wait_for_code(since=0, timeout=5, sleep=lambda s: None, log=lambda m: None) is None


def test_nothing_configured_means_no_reader(monkeypatch):
    monkeypatch.setattr(gmail, "configured", lambda token_path=None: False)
    monkeypatch.delenv("PILOT_IMAP_USER", raising=False)
    assert not inbox.available()


# --- the submission side ----------------------------------------------------------

class FakePage:
    """Shows the code prompt for a few polls, then the confirmation."""

    def __init__(self, screens):
        self.screens, self.url = list(screens), "https://job-boards.greenhouse.io/x"

    def wait_for_timeout(self, ms):
        if len(self.screens) > 1:
            self.screens.pop(0)

    def inner_text(self, selector):
        return self.screens[0]

    def evaluate(self, script, *args):
        return False


def test_waiting_for_a_typed_code_does_not_end_on_the_code_prompt():
    page = FakePage(["Enter the security code we emailed you"] * 3 + ["Thank you for applying!"])
    assert apply.wait_until_confirmed(page, "", timeout_s=30) == "confirmed"


def test_a_rejected_code_is_reported_as_such():
    assert common.classify_outcome("https://x", "The security code is invalid") == "code_invalid"


def test_a_held_greenhouse_application_may_be_retried_and_does_not_use_the_cap():
    conn = db.connect(":memory:")
    apply.ensure_schema(conn)
    conn.execute("INSERT INTO jobs (id, source, source_id, company, title, url, content_hash, fetched_at,"
                 " first_seen_at) VALUES (1,'greenhouse','1','C','T','u','h','t','t')")
    for status in ("code_required", "captcha"):
        conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                     " created_at, updated_at) VALUES (1,'live',?,'{}','[]',1,?,?)", (status, db.now(), db.now()))
    assert apply.live_attempts(conn, 1) == []
    assert apply.submitted_today(conn) == 0
    conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                 " created_at, updated_at) VALUES (1,'live','unknown','{}','[]',1,?,?)", (db.now(), db.now()))
    assert len(apply.live_attempts(conn, 1)) == 1
    assert apply.submitted_today(conn) == 1


def test_another_companys_code_is_never_used_while_waiting_for_ours(token):
    now = time.time()
    mails = {"a": gh_mail("Security code for your application to Databricks", "12345678", now - 40)}

    def handler(request):
        if request.url.path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": k} for k in mails]})
        return httpx.Response(200, json=mails[request.url.path.rsplit("/", 1)[1]])

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert gmail.latest_code(now - 120, company="Together AI", http=http, token_path=token) is None
    mails["b"] = gh_mail("Security code for your application to Together AI", "87654321", now - 2)
    assert gmail.latest_code(now - 120, company="Together AI", http=http, token_path=token) == "87654321"


def test_a_rejected_code_leaves_the_application_retryable():
    assert "code_invalid" in apply.NOT_SENT


def test_a_form_that_refused_submit_with_validation_errors_may_be_retried():
    assert "invalid" in apply.NOT_SENT and "unknown" not in apply.NOT_SENT
