"""SmartRecruiters career sites, through the public Posting API.

PhonePe moved its board here from Greenhouse in November 2026 (163 postings, 120
in Bengaluru), so this source exists to keep reading it. No auth, two endpoints:

  GET /v1/companies/{company}/postings?country=in&limit=100&offset=N
    -> {"totalFound": N, "content": [{id, name, location{city, region, country,
                                       remote}, releasedDate}]}
  GET /v1/companies/{company}/postings/{id}
    -> {..., postingUrl, jobAd: {sections: {companyDescription, jobDescription,
                                            qualifications, additionalInformation}}}

The list has no description, so titles and places are checked with the
pipeline's own rules before any detail call, as the Workday source does.
The pilot cannot fill SmartRecruiters forms: these jobs go on his own list.
"""
import time

import httpx

from .. import filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

LIST_URL = "https://api.smartrecruiters.com/v1/companies/{company}/postings"
DETAIL_URL = "https://api.smartrecruiters.com/v1/companies/{company}/postings/{id}"
PAGE = 100
MAX_PAGES = 5
MAX_DETAILS = 60
PAUSE = 0.5
SECTIONS = ("companyDescription", "jobDescription", "qualifications", "additionalInformation")


def place(location):
    location = location or {}
    country = (location.get("country") or "").upper()
    text = ", ".join(x for x in (location.get("city"), location.get("region"),
                                 "India" if country == "IN" else country) if x)
    return f"Remote, {text}" if location.get("remote") else text


def describe(detail):
    sections = ((detail or {}).get("jobAd") or {}).get("sections") or {}
    parts = []
    for key in SECTIONS:
        section = sections.get(key) or {}
        if section.get("text"):
            parts.append(f"{section.get('title') or ''}\n{strip_html(section['text'])}".strip())
    return "\n\n".join(parts)


def worth_a_detail_call(entry):
    title = entry.get("name") or ""
    return (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)
            and jobfilter.location_ok(place(entry.get("location")), ""))


def to_job(entry, detail, company, token):
    return Job(
        source="smartrecruiters",
        source_id=str(entry["id"]),
        company=company,
        title=(entry.get("name") or "").strip(),
        location=place(entry.get("location")) or None,
        url=(detail or {}).get("postingUrl")
        or f"https://jobs.smartrecruiters.com/{token}/{entry['id']}",
        posted_at=(entry.get("releasedDate") or "")[:10] or None,
        jd_text=describe(detail),
    )


def fetch(token, company, client=None, sleep=time.sleep):
    owned = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        entries = []
        for page in range(MAX_PAGES):
            response = client.get(LIST_URL.format(company=token),
                                  params={"country": "in", "limit": PAGE, "offset": page * PAGE})
            response.raise_for_status()
            body = response.json()
            entries.extend(body.get("content") or [])
            if len(entries) >= (body.get("totalFound") or 0) or not body.get("content"):
                break
        jobs = []
        for entry in filter(worth_a_detail_call, entries):
            if len(jobs) >= MAX_DETAILS:
                break
            if jobs:
                sleep(PAUSE)
            try:
                detail = client.get(DETAIL_URL.format(company=token, id=entry["id"]))
                detail.raise_for_status()
                detail = detail.json()
            except (httpx.HTTPError, ValueError):
                continue
            if detail.get("active") is False:
                continue
            jobs.append(to_job(entry, detail, company, token))
        return jobs
    finally:
        if owned:
            client.close()
