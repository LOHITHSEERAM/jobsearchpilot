"""Atlassian's careers listing: one public JSON document with every opening.

  GET https://www.atlassian.com/endpoint/careers/listings
    -> [{id, title, locations: ["Bengaluru - India - ...", "Remote - India - Remote"],
         category, overview, responsibilities, qualifications, compensation,
         applyUrl}]

216 openings on 2026-11-30, 19 of them in Bengaluru. Descriptions are inline,
so there are no detail calls. Applications go through Atlassian's iCIMS site,
which the pilot cannot fill: these jobs go on his own list.
"""
import re

import httpx

from .. import filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

LISTINGS_URL = "https://www.atlassian.com/endpoint/careers/listings"
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Accept": "application/json"}
SPACES = re.compile(r"\s+")
SECTIONS = (("overview", ""), ("responsibilities", "Responsibilities"),
            ("qualifications", "Qualifications"), ("compensation", "Compensation"))


def place(locations):
    """'Bengaluru - India -   Bengaluru,  560071 India' -> 'Bengaluru - India'."""
    names = []
    for raw in locations or []:
        parts = [SPACES.sub(" ", p).strip() for p in str(raw).split(" - ")]
        name = " - ".join(p for p in parts[:2] if p)
        if name and name not in names:
            names.append(name)
    return "; ".join(names)


def describe(entry):
    parts = []
    for key, label in SECTIONS:
        text = strip_html(entry.get(key))
        if text:
            parts.append(f"{label}\n{text}".strip())
    return "\n\n".join(parts)


def parse(payload, company):
    jobs = []
    for entry in payload or []:
        title = entry.get("title") or ""
        location = place(entry.get("locations"))
        if not (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)
                and jobfilter.location_ok(location, "")):
            continue
        jobs.append(Job(
            source="atlassian",
            source_id=str(entry.get("id")),
            company=company,
            title=title,
            location=location or None,
            url=entry.get("applyUrl") or (entry.get("portalJobPost") or {}).get("portalUrl") or "",
            posted_at=None,      # the listing carries no date
            jd_text=describe(entry),
        ))
    return jobs


def fetch(token, company, client=None):
    owned = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=30.0, follow_redirects=True)
    try:
        response = client.get(LISTINGS_URL)
        response.raise_for_status()
        return parse(response.json(), company)
    finally:
        if owned:
            client.close()
