"""Read Greenhouse's emailed security code, so a flagged submission can finish
without a human.

Greenhouse's invisible reCAPTCHA sometimes answers Submit with "we sent an
8-character code to your email" instead of accepting the application; the
application is not sent until that code is typed in. This reads ONLY recent
messages that mention a security code, read-only, over IMAP with an app
password - and only when the user has configured one:

    PILOT_IMAP_USER=you@gmail.com
    PILOT_IMAP_PASSWORD=<a Google app password, not the account password>
    PILOT_IMAP_HOST=imap.gmail.com        (default)

Without those variables wait_for_code() returns None immediately and the
application is parked with a notification instead.
"""
import email
import imaplib
import os
import re
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

TOKEN_RE = re.compile(r"\b[A-Za-z0-9]{8}\b")
ANCHOR_RE = re.compile(r"(security|verification)\s+code|\bcode\b", re.I)
STOPWORDS = {"security", "password", "position", "received", "complete", "continue", "greenhouse",
             "verified", "required", "employer", "application"}


def code_like(token):
    """An 8-character code mixes digits and letters, or capitals inside the
    word. Ordinary words ("received", "Security") and bare numbers (dates,
    phone fragments) are not codes."""
    if token.lower() in STOPWORDS:
        return False
    digits = sum(c.isdigit() for c in token)
    uppers = sum(c.isupper() for c in token)
    lowers = sum(c.islower() for c in token)
    if digits and (uppers or lowers):
        return True
    if digits:
        return False
    if uppers == len(token):
        return True
    return uppers >= 2 and lowers >= 1


def configured():
    return bool(os.getenv("PILOT_IMAP_USER") and os.getenv("PILOT_IMAP_PASSWORD"))


# Greenhouse's real wording (2026-11-27): "Copy and paste this code into the
# security code field on your application: 01586142". Codes can be ALL DIGITS,
# so a token right after "... code ...:" is taken whatever it is made of.
LABELLED_RE = re.compile(r"(?:security|verification)\s+code\b[^:\n]{0,80}:\s*([A-Za-z0-9]{8})\b", re.I)


def extract_code(text):
    """The 8-character code in a message body, or None. Pure. Looks after the
    first mention of "code" first, then anywhere."""
    text = text or ""
    labelled = LABELLED_RE.search(text)
    if labelled and labelled.group(1).lower() not in STOPWORDS:
        return labelled.group(1)
    anchor = ANCHOR_RE.search(text)
    for begin in ([anchor.end()] if anchor else []) + [0]:
        for match in TOKEN_RE.finditer(text, begin):
            if code_like(match.group(0)):
                return match.group(0)
    return None


def _body(message):
    parts = []
    for part in message.walk() if message.is_multipart() else [message]:
        if part.get_content_type() in ("text/plain", "text/html"):
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
            parts.append(re.sub(r"<[^>]+>", " ", text))
    return "\n".join(parts)


def latest_code(since):
    host = os.getenv("PILOT_IMAP_HOST", "imap.gmail.com")
    box = imaplib.IMAP4_SSL(host)
    try:
        box.login(os.environ["PILOT_IMAP_USER"], os.environ["PILOT_IMAP_PASSWORD"])
        box.select("INBOX", readonly=True)
        day = datetime.fromtimestamp(since).strftime("%d-%b-%Y")
        _, data = box.search(None, f'(SINCE {day} TEXT "code")')
        for number in reversed((data[0] or b"").split()[-15:]):
            _, fetched = box.fetch(number, "(RFC822)")
            message = email.message_from_bytes(fetched[0][1])
            try:
                sent = parsedate_to_datetime(message["Date"]).timestamp()
            except Exception:
                sent = since
            if sent < since:
                continue
            subject = str(message.get("Subject") or "")
            body = _body(message)
            if not re.search(r"security code|verification code", subject + body, re.I):
                continue
            code = extract_code(body)
            if code:
                return code
        return None
    finally:
        try:
            box.logout()
        except Exception:
            pass


def readers(company=None):
    """Every configured way of reading the code: the Gmail MCP connector first
    (pilot/gmail.py), then IMAP with an app password."""
    from . import gmail
    out = []
    if gmail.configured():
        out.append(("gmail", lambda since: gmail.latest_code(since, company=company)))
    if configured():
        out.append(("imap", latest_code))
    return out


def available():
    return bool(readers())


def wait_for_code(since, timeout=300, poll=12, company=None, log=print, sleep=time.sleep):
    sources = readers(company)
    if not sources:
        return None
    failed = set()
    deadline = time.time() + timeout
    while time.time() < deadline:
        for name, read in sources:
            if name in failed:
                continue
            try:
                code = read(since)
            except Exception as error:
                log(f"    inbox ({name}): {type(error).__name__}: {str(error)[:140]}")
                failed.add(name)
                continue
            if code:
                log(f"    inbox ({name}): security code found")
                return code
        if len(failed) == len(sources):
            return None
        sleep(poll)
    return None
