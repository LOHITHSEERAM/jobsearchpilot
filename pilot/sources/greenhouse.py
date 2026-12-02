import html
import re

import httpx

from ..models import Job

BOARD_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
JOB_URL = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{job_id}?questions=true"
BREAK_RE = re.compile(r"<br\s*/?>", re.I)
BLOCK_END_RE = re.compile(r"</(p|div|li|h[1-6]|tr)>", re.I)
TAG_RE = re.compile(r"<[^>]+>")


def strip_html(raw):
    if not raw:
        return ""
    text = html.unescape(raw)
    text = BREAK_RE.sub("\n", text)
    text = BLOCK_END_RE.sub("\n\n", text)
    text = TAG_RE.sub("", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def parse(payload, company):
    jobs = []
    for entry in payload.get("jobs", []):
        published = entry.get("first_published") or entry.get("updated_at") or ""
        jobs.append(
            Job(
                source="greenhouse",
                source_id=str(entry["id"]),
                company=company,
                title=entry["title"],
                location=(entry.get("location") or {}).get("name"),
                url=entry["absolute_url"],
                posted_at=published[:10] or None,
                jd_text=strip_html(entry.get("content")),
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(BOARD_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)


def fetch_questions(token, job_id):
    """Return the posting's application form, or [] if it cannot be read.

    Greenhouse is the only one of the three boards that exposes the real form.
    This matters because the knockout question is the only documented automatic
    rejection in the stack, and 88.1% of posting TEXT is silent about the
    sponsorship requirement that the form makes mandatory.

    Returns a list of {"label", "required", "fields": [{"type"}]}.
    """
    try:
        response = httpx.get(JOB_URL.format(token=token, job_id=job_id),
                             timeout=20.0, follow_redirects=True)
        response.raise_for_status()
    except httpx.HTTPError:
        return []
    return response.json().get("questions") or []
