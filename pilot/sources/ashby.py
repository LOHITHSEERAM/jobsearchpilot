import httpx

from ..models import Job
from .greenhouse import strip_html

BOARD_URL = "https://api.ashbyhq.com/posting-api/job-board/{token}"


def parse(payload, company):
    jobs = []
    for entry in payload.get("jobs", []):
        body = entry.get("descriptionPlain") or strip_html(entry.get("descriptionHtml"))
        published = entry.get("publishedAt") or entry.get("updatedAt") or ""
        jobs.append(
            Job(
                source="ashby",
                source_id=str(entry["id"]),
                company=company,
                title=entry["title"],
                location=entry.get("location"),
                url=entry.get("jobUrl") or entry.get("applyUrl") or "",
                posted_at=published[:10] or None,
                jd_text=body,
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(BOARD_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)
