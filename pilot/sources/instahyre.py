import os
import random
import time
from datetime import date

import httpx

from ..models import Job
from .greenhouse import strip_html

SEARCH_URL = "https://www.instahyre.com/api/v1/job_search"
# Public (no login): the full posting behind a search hit. The search alone gives
# a title and skill tags, which is too little to score on.
DETAIL_URL = "https://www.instahyre.com/api/v1/employer_public_jobs/{id}"
DETAIL_BUDGET = int(os.getenv("PILOT_INSTAHYRE_BUDGET", "250"))
FULL = "SOURCE: Instahyre posting."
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


def describe_detail(detail, employer=None):
    """The full posting as scoring text; None when there is no description."""
    if not isinstance(detail, dict) or not (detail.get("description") or "").strip():
        return None
    employer = employer or {}
    company = detail.get("hiring_company_name") or employer.get("company_name") or "Unknown"
    locations = detail.get("locations")
    if isinstance(locations, list):
        locations = ", ".join(str(place) for place in locations)
    parts = [FULL, "", f"Role: {detail.get('title') or ''}", f"Company: {company}",
             f"Locations: {locations or 'unspecified'}"]
    low, high = detail.get("workex_min"), detail.get("workex_max")
    if low is not None and high is not None:
        parts.append(f"Experience required: {low}-{high} years")
    keywords = detail.get("keywords") or []
    if keywords:
        parts.append(f"Required skills: {', '.join(str(k) for k in keywords)}")
    if employer.get("company_tagline"):
        parts.append(f"Company tagline: {employer['company_tagline']}")
    if employer.get("employee_count"):
        parts.append(f"Employee count: {employer['employee_count']}")
    if employer.get("instahyre_note"):
        parts.append(f"About the company: {employer['instahyre_note']}")
    parts += ["", strip_html(detail["description"])]
    return "\n".join(parts).strip()


def _known():
    """Instahyre postings already stored with their full description: reused as
    they are, so neither the posting nor its score is fetched again."""
    from .. import db
    conn = db.connect()
    try:
        rows = conn.execute("SELECT source_id, jd_text FROM jobs WHERE source = 'instahyre'"
                            " AND jd_text LIKE ?", (FULL + "%",)).fetchall()
    finally:
        conn.close()
    return {r["source_id"]: r["jd_text"] for r in rows}


def _delay():
    time.sleep(random.uniform(1.0, 2.5))


def _years():
    try:
        from .. import applicant
        return int((applicant.load().get("work") or {}).get("total_years") or 7)
    except Exception:
        return 7


# Backend alone lists 7,557 jobs (3,806 in Bangalore, 2026-11-30); three pages
# read 105 of them. `years` keeps the jobs open to his experience (4,058), and
# eight pages a function reach well past the first screen.
def fetch(max_pages=8, log=print):
    from ..filter import apply_rules

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    collected, employers = [], {}
    years = _years()
    with httpx.Client(headers=headers, timeout=25.0, follow_redirects=True) as client:
        for function_id in JOB_FUNCTIONS:
            for index in range(max_pages):
                params = {
                    "limit": PAGE_SIZE,
                    "offset": index * PAGE_SIZE,
                    "job_functions": function_id,
                    "years": years,
                }
                response = client.get(SEARCH_URL, params=params)
                _delay()
                if response.status_code != 200:
                    break
                payload = response.json()
                page = parse(payload)
                if not page:
                    break
                collected.extend(page)
                for entry in payload.get("objects", []):
                    employers[str(entry.get("id"))] = entry.get("employer") or {}

        survivors, _ = apply_rules(collected, date.today())
        return describe_all(client, survivors, employers, log=log)


def describe_all(client, jobs, employers, log=print, budget=None):
    """Swap each summary for the full posting; drop postings Instahyre has closed.
    A posting not read this run (budget, error) keeps its summary until next run."""
    known = _known()
    budget = DETAIL_BUDGET if budget is None else budget
    kept, closed, missed = [], 0, 0
    for job in jobs:
        if job.source_id in known:
            job.jd_text = known[job.source_id]
            kept.append(job)
            continue
        if budget <= 0:
            missed += 1
            kept.append(job)
            continue
        budget -= 1
        try:
            response = client.get(DETAIL_URL.format(id=job.source_id))
            detail = response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            detail = None
        _delay()
        if isinstance(detail, dict) and detail.get("is_active") is False:
            closed += 1
            continue
        text = describe_detail(detail, employers.get(job.source_id))
        if text:
            job.jd_text = text
        else:
            missed += 1
        kept.append(job)
    if log:
        log(f"  instahyre: {len(kept)} kept, {closed} closed" +
            (f", {missed} still summary-only" if missed else ""))
    return kept
