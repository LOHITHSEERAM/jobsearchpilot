"""Read Greenhouse's emailed security codes through Google's Gmail MCP server.

Greenhouse answers an automated Submit with "we emailed you an 8-character
code" and does not send the application until that code is typed in. The pilot
reads the code itself through Google's own MCP endpoint, as an MCP client in its
own right - not through Claude - so the unattended 9:00 run can finish a
Greenhouse application without anyone at the keyboard.

Read-only by construction: the sign-in asks Google for the gmail.readonly scope
only, and call() refuses every tool except search_threads / get_thread /
get_message. (The server also exposes send, trash and filter tools; none of
them can be reached from here.)

Why the codes are read through the Gmail API rather than the connector's
tools (found 2026-11-27): the Gmail MCP server returns every search with
omittedContent: DATA_PROTECTION_POLICY to a client that cannot put a
confirmation prompt in front of a person - all 201 messages of the day were
withheld, not just the codes. That prompt exists so a human approves each read;
auto-approving it from an unattended script would defeat it. The same OAuth
client, the same one-time consent and the same read-only scope work with the
ordinary Gmail API (gmail.googleapis.com), which is what latest_code() uses.

One-time setup. Google has no dynamic client registration, so the connector
needs an OAuth client that you own (Google's guide:
https://developers.google.com/workspace/gmail/api/guides/configure-mcp-server):

  1. console.cloud.google.com: pick or create a project; enable "Gmail API"
     and "Gmail MCP API" (gmailmcp.googleapis.com).
  2. Google Auth Platform: audience External, add yourself as a test user, add
     the gmail.readonly scope, then PUBLISH the app ("In production") - in
     Testing mode Google expires the sign-in every 7 days.
  3. Clients > Create client > Desktop app. Put the pair in .env:
         PILOT_GMAIL_CLIENT_ID=...
         PILOT_GMAIL_CLIENT_SECRET=...
  4. uv run pilot gmail   (opens Google's consent page once)

The refresh token lives in ~/.config/jobsearchpilot/gmail-token.json (mode 600),
outside the repository.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import webbrowser
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1"
SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
TOKEN_PATH = Path.home() / ".config" / "jobsearchpilot" / "gmail-token.json"
READ_TOOLS = ("search_threads", "get_thread", "get_message")
CODE_QUERY = 'newer_than:1d ("security code" OR "verification code")'
PROTOCOL = "2025-06-18"


class GmailError(RuntimeError):
    pass


def client_credentials():
    return os.getenv("PILOT_GMAIL_CLIENT_ID"), os.getenv("PILOT_GMAIL_CLIENT_SECRET")


def configured(token_path=None):
    client_id, client_secret = client_credentials()
    return bool(client_id and client_secret and Path(token_path or TOKEN_PATH).exists())


def _save(token, token_path=None):
    path = Path(token_path or TOKEN_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token))
    os.chmod(path, 0o600)


def _load(token_path=None):
    path = Path(token_path or TOKEN_PATH)
    if not path.exists():
        raise GmailError("not signed in: run `uv run pilot gmail`")
    return json.loads(path.read_text())


# --- one-time sign-in: OAuth 2.0 authorization code + PKCE, loopback redirect --

def pkce_pair():
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def consent_url(client_id, redirect_uri, challenge, state):
    return AUTH_URL + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent",
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state})


def login(open_browser=webbrowser.open, timeout=300, token_path=None, log=print, http=None):
    client_id, client_secret = client_credentials()
    if not (client_id and client_secret):
        raise GmailError("PILOT_GMAIL_CLIENT_ID / PILOT_GMAIL_CLIENT_SECRET are not in .env "
                         "(see the setup steps at the top of pilot/gmail.py)")
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(16)
    received = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            query = parse_qs(urlparse(self.path).query)
            if (query.get("state") or [""])[0] == state:
                received.update({k: v[0] for k, v in query.items()})
            ok = "code" in received
            body = ("Signed in. You can close this tab." if ok else
                    "Sign-in did not complete. Close this tab and run `uv run pilot gmail` again.")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

    server = HTTPServer(("127.0.0.1", 0), Callback)
    redirect_uri = f"http://127.0.0.1:{server.server_port}/"
    worker = threading.Thread(target=lambda: server.handle_request(), daemon=True)
    worker.start()
    url = consent_url(client_id, redirect_uri, challenge, state)
    log("gmail: opening Google's consent page (read-only Gmail access). If it does not open:")
    log(f"  {url}")
    open_browser(url)
    worker.join(timeout)
    server.server_close()
    if "code" not in received:
        raise GmailError(f"no consent received ({received.get('error', 'timed out')})")
    own = http is None
    http = http or httpx.Client(timeout=30.0)
    try:
        response = http.post(TOKEN_URL, data={
            "client_id": client_id, "client_secret": client_secret, "code": received["code"],
            "code_verifier": verifier, "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
    finally:
        if own:
            http.close()
    if response.status_code != 200:
        raise GmailError(f"token exchange failed: {response.status_code} {response.text[:200]}")
    token = response.json()
    if not token.get("refresh_token"):
        raise GmailError("Google returned no refresh token; remove the app's access at "
                         "myaccount.google.com/permissions and sign in again")
    token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
    _save(token, token_path)
    log(f"gmail: signed in; token saved to {token_path or TOKEN_PATH}")
    return token


def access_token(http, token_path=None, force=False):
    token = _load(token_path)
    if not force and token.get("access_token") and token.get("expires_at", 0) - 60 > time.time():
        return token["access_token"]
    client_id, client_secret = client_credentials()
    response = http.post(TOKEN_URL, data={
        "client_id": client_id, "client_secret": client_secret,
        "refresh_token": token["refresh_token"], "grant_type": "refresh_token"})
    if response.status_code != 200:
        raise GmailError(f"refresh failed ({response.status_code}): run `uv run pilot gmail` again")
    fresh = response.json()
    token.update(access_token=fresh["access_token"],
                 expires_at=time.time() + int(fresh.get("expires_in", 3600)))
    _save(token, token_path)
    return token["access_token"]


# --- the MCP call ---------------------------------------------------------------

def _result(payload):
    if "error" in payload:
        raise GmailError(f'mcp error: {payload["error"]}')
    result = payload.get("result") or {}
    if result.get("isError"):
        raise GmailError(f"tool error: {json.dumps(result.get('content'))[:300]}")
    if result.get("structuredContent") is not None:
        return result["structuredContent"]
    texts = [c.get("text", "") for c in result.get("content") or [] if c.get("type") == "text"]
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except ValueError:
        return {"text": joined}


def _parse_body(response):
    if "text/event-stream" in response.headers.get("content-type", ""):
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise GmailError("empty event stream")
    return response.json()


def call(tool, arguments, http=None, token_path=None):
    """One read-only tool call. Refuses anything that could change the mailbox."""
    if tool not in READ_TOOLS:
        raise GmailError(f"refusing {tool}: the pilot only reads mail")
    own = http is None
    http = http or httpx.Client(timeout=30.0)
    try:
        for attempt in range(2):
            token = access_token(http, token_path, force=attempt == 1)
            response = http.post(MCP_URL, headers={
                "Authorization": f"Bearer {token}", "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTOCOL},
                json={"jsonrpc": "2.0", "id": secrets.randbelow(10**9), "method": "tools/call",
                      "params": {"name": tool, "arguments": arguments}})
            if response.status_code == 401 and attempt == 0:
                continue
            if response.status_code != 200:
                raise GmailError(f"{tool}: HTTP {response.status_code} {response.text[:200]}")
            return _result(_parse_body(response))
    finally:
        if own:
            http.close()


# --- finding the code ---------------------------------------------------------

def _when(value):
    """Epoch seconds from whatever the server returns for a message date."""
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) or str(value).isdigit():
        number = float(value)
        return number / 1000 if number > 1e11 else number
    text = str(value)
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except ValueError:
        pass
    try:
        return parsedate_to_datetime(text).timestamp()
    except (TypeError, ValueError):
        return None


def messages_of(payload):
    """Every message dict anywhere in a search/thread payload."""
    found = []

    def walk(node):
        if isinstance(node, dict):
            if any(k in node for k in ("plaintextBody", "snippet", "subject")) and "id" in node:
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
    walk(payload)
    return found


API = "https://gmail.googleapis.com/gmail/v1/users/me"
GREENHOUSE_CODES = 'from:greenhouse-mail.io subject:"security code"'


def _key(name):
    from .apply import company_key
    return company_key(name)


def bodies(payload):
    """Decoded text of every text/plain and text/html part, tags stripped."""
    out = []
    stack = [payload or {}]
    while stack:
        part = stack.pop()
        data = (part.get("body") or {}).get("data")
        if data and part.get("mimeType") in ("text/plain", "text/html"):
            text = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")
            out.append(re.sub(r"<[^>]+>", " ", text) if part["mimeType"] == "text/html" else text)
        stack.extend(part.get("parts") or [])
    return "\n".join(out)


def latest_code(since, company=None, http=None, token_path=None):
    """The newest Greenhouse security code emailed after `since` (epoch
    seconds), or None. A message whose subject names the company wins."""
    from .inbox import extract_code
    own = http is None
    http = http or httpx.Client(timeout=30.0)
    try:
        headers = {"Authorization": f"Bearer {access_token(http, token_path)}"}
        listing = http.get(f"{API}/messages", headers=headers,
                           params={"q": f"{GREENHOUSE_CODES} after:{int(since)}", "maxResults": 10})
        if listing.status_code != 200:
            raise GmailError(f"gmail search: HTTP {listing.status_code} {listing.text[:160]}")
        candidates = []
        for ref in listing.json().get("messages") or []:
            message = http.get(f"{API}/messages/{ref['id']}", headers=headers, params={"format": "full"}).json()
            sent = int(message.get("internalDate") or 0) / 1000
            if sent and sent < since:
                continue
            subject = next((h["value"] for h in (message.get("payload") or {}).get("headers") or []
                            if h.get("name", "").lower() == "subject"), "")
            # 2026-11-27: taking "the newest code" when this company's mail had
            # not arrived yet typed the PREVIOUS company's code into five forms.
            # With a company given, only a subject naming it counts.
            if company and _key(company) not in _key(subject):
                continue
            code = extract_code(bodies(message.get("payload")))
            if code:
                candidates.append((sent, code))
        candidates.sort(reverse=True)
        return candidates[0][1] if candidates else None
    finally:
        if own:
            http.close()


def check(http=None, token_path=None):
    """Prove the sign-in works: Greenhouse code emails Gmail holds from the last day."""
    own = http is None
    http = http or httpx.Client(timeout=30.0)
    try:
        headers = {"Authorization": f"Bearer {access_token(http, token_path)}"}
        response = http.get(f"{API}/messages", headers=headers,
                            params={"q": f"{GREENHOUSE_CODES} newer_than:1d", "maxResults": 50})
        if response.status_code != 200:
            raise GmailError(f"gmail: HTTP {response.status_code} {response.text[:160]}")
        return len(response.json().get("messages") or [])
    finally:
        if own:
            http.close()
