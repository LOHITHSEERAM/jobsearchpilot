"""Amazon's own job site, through the JSON behind its search page.

Amazon is the largest employer that showed up on Instahyre and LinkedIn with no
board in companies.yaml (15 postings on 2026-11-30), and amazon.jobs listed 216
software-development roles in Bengaluru that day. One endpoint, no auth:

  GET /en/search.json?normalized_country_code[]=IND&normalized_city_name[]=<city>
                     &category[]=<category>&result_limit=100&offset=N&sort=recent
    -> {"hits": N, "jobs": [{id_icims, title, normalized_location, posted_date,
                             job_path, description, basic_qualifications,
                             preferred_qualifications}]}

The list already carries the full description, so there are no detail calls.
Token is "<city>/<category>", e.g. "Bengaluru/software-development". With no
city ("/software-development") it searches each city in applicant.yaml
location.accepted_cities. Applying needs an Amazon login, so these jobs go on
the apply-yourself list.
"""
from datetime import datetime

import httpx

from .. import applicant, filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

SEARCH_URL = "https://www.amazon.jobs/en/search.json"
SITE = "https://www.amazon.jobs"
PAGE = 100
MAX_PAGES = 5
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Accept": "application/json"}


def iso_day(text):
    try:
        return datetime.strptime((text or "").strip(), "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def describe(entry):
    parts = [strip_html(entry.get("description"))]
    for key, label in (("basic_qualifications", "Basic qualifications"),
                       ("preferred_qualifications", "Preferred qualifications")):
        if entry.get(key):
            parts.append(f"{label}\n{strip_html(entry[key])}")
    return "\n\n".join(p for p in parts if p)


def parse(payload, company):
    jobs = []
    for entry in payload.get("jobs") or []:
        title = entry.get("title") or ""
        # Thousands of postings, no detail calls: drop the obvious misses here so
        # the database holds what the pipeline could ever use.
        if not (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)):
            continue
        jobs.append(Job(
            source="amazon",
            source_id=str(entry.get("id_icims") or entry.get("id")),
            company=company,
            title=title,
            location=entry.get("normalized_location") or entry.get("location"),
            url=SITE + (entry.get("job_path") or ""),
            posted_at=iso_day(entry.get("posted_date")),
            jd_text=describe(entry),
        ))
    return jobs


def fetch(token, company, client=None):
    city, _, category = (token or "").partition("/")
    cities = [city] if city else applicant.search_cities(applicant.settings())
    params = {"normalized_country_code[]": "IND", "result_limit": PAGE, "sort": "recent"}
    if cities:
        params["normalized_city_name[]"] = cities
    if category:
        params["category[]"] = category
    owned = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=30.0, follow_redirects=True)
    try:
        jobs, seen = [], 0
        for page in range(MAX_PAGES):
            response = client.get(SEARCH_URL, params={**params, "offset": page * PAGE})
            response.raise_for_status()
            body = response.json()
            batch = body.get("jobs") or []
            seen += len(batch)
            jobs.extend(parse(body, company))
            if not batch or seen >= (body.get("hits") or 0):
                break
        return jobs
    finally:
        if owned:
            client.close()
