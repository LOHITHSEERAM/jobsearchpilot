from datetime import datetime, timezone

import httpx

from ..models import Job
from .greenhouse import strip_html

POSTINGS_URL = "https://api.lever.co/v0/postings/{token}?mode=json"


def epoch_to_date(value):
    if not value:
        return None
    return datetime.fromtimestamp(value / 1000, tz=timezone.utc).date().isoformat()


def parse(payload, company):
    jobs = []
    for entry in payload:
        body = entry.get("descriptionPlain") or strip_html(entry.get("description"))
        jobs.append(
            Job(
                source="lever",
                source_id=str(entry["id"]),
                company=company,
                title=entry["text"],
                location=(entry.get("categories") or {}).get("location"),
                url=entry.get("hostedUrl") or entry.get("applyUrl") or "",
                posted_at=epoch_to_date(entry.get("createdAt")),
                jd_text=body,
            )
        )
    return jobs


def fetch(token, company):
    response = httpx.get(POSTINGS_URL.format(token=token), timeout=20.0,
                         follow_redirects=True)
    response.raise_for_status()
    return parse(response.json(), company)
