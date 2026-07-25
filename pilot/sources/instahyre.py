import random
import time
from datetime import date

import httpx

from ..models import Job

SEARCH_URL = "https://www.instahyre.com/api/v1/job_search"
JOB_FUNCTIONS = [10, 1, 76]
PAGE_SIZE = 35

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _describe(entry, employer):
    parts = [
        "SOURCE: Instahyre listing summary. Instahyre does not expose the full job",
        "description, so judge this on the title, required skills, and company",
        "context below. Note the limited detail in your gaps.",
        "",
        f"Role: {entry.get('title') or ''}",
        f"Company: {employer.get('company_name') or 'Unknown'}",
        f"Locations: {entry.get('locations') or 'unspecified'}",
    ]
    if employer.get("company_tagline"):
        parts.append(f"Company tagline: {employer['company_tagline']}")
    if employer.get("employee_count"):
        parts.append(f"Employee count: {employer['employee_count']}")
    if employer.get("company_founded"):
        parts.append(f"Founded: {employer['company_founded']}")
    if employer.get("instahyre_note"):
        parts.append(f"About the company: {employer['instahyre_note']}")
    keywords = entry.get("keywords") or []
    if keywords:
        parts.append(f"Required skills: {', '.join(str(k) for k in keywords)}")
    return "\n".join(parts)


def parse(payload):
    jobs = []
    for entry in payload.get("objects", []):
        employer = entry.get("employer") or {}
        jobs.append(Job(
            source="instahyre",
            source_id=str(entry["id"]),
            company=employer.get("company_name") or "Unknown",
            title=entry.get("title") or "",
            location=entry.get("locations") or None,
            url=entry.get("public_url") or "",
            posted_at=None,
            jd_text=_describe(entry, employer),
        ))
    return jobs


def _delay():
    time.sleep(random.uniform(1.0, 2.5))


def fetch(max_pages=3):
    from ..filter import apply_rules

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    collected = []
    with httpx.Client(headers=headers, timeout=25.0, follow_redirects=True) as client:
        for function_id in JOB_FUNCTIONS:
            for index in range(max_pages):
                params = {
                    "limit": PAGE_SIZE,
                    "offset": index * PAGE_SIZE,
                    "job_functions": function_id,
                }
                response = client.get(SEARCH_URL, params=params)
                _delay()
                if response.status_code != 200:
                    break
                page = parse(response.json())
                if not page:
                    break
                collected.extend(page)

    survivors, _ = apply_rules(collected, date.today())
    return survivors
