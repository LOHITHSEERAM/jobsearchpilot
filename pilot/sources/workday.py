"""Workday career sites, through the public CXS JSON API.

Why this source matters more than the three ATS boards combined
---------------------------------------------------------------
Workday carries roughly 64.6% of crawled Indian tech postings and 38.2% of
strictly-GCC ones, across 242 separate tenants. Until now `pilot` had no Workday
source at all, so the single largest channel into Indian GCC and MNC hiring was
invisible to the pipeline.

It needs no MCP server, no browser and no auth. Two endpoints, measured live on
2026-11-22:

  POST /wday/cxs/{tenant}/{site}/jobs
       {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "..."}
    -> {"total": N, "jobPostings": [{title, externalPath, locationsText,
                                     postedOn, bulletFields}]}

  GET  /wday/cxs/{tenant}/{site}{externalPath}
    -> {"jobPostingInfo": {title, jobDescription (HTML), location, country,
                           startDate (ISO), externalUrl, canApply, ...}}

The list endpoint carries no description and only a relative "Posted 30+ Days
Ago", so the real posting date and JD only come from the detail call. That is one
request per job, so titles are pre-filtered with the pipeline's own cheap title
rules first - fetching 300 descriptions to discard 290 of them is both slow and
rude to the host.
"""

import re
import time
from urllib.parse import urlparse

import httpx

from .. import filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

LIST_URL = "https://{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}/jobs"
DETAIL_URL = "https://{host}.myworkdayjobs.com/wday/cxs/{tenant}/{site}{path}"

PAGE = 20
MAX_PAGES = 5          # 100 postings per tenant per run is plenty
MAX_DETAILS = 40       # hard ceiling on detail calls per tenant

# A full run walks many tenants and makes one detail request per surviving
# posting, which is enough traffic to get a 429 - observed from NVIDIA on
# 2026-11-22. Be a well-behaved client: pace requests, and back off rather than
# hammering a host that has just asked us to stop.
PAUSE = 1.0
RETRIES = 4
BACKOFF = 3.0

# Workday throttles per source IP across ALL tenants, not per tenant, so walking
# 48 boards back to back trips it even on first contact with a given host
# (observed on Nasdaq and Barclays, 2026-11-22). Hence the slow pace and the
# patient backoff: 3s, 9s, 27s.

# Boards run to thousands of postings and the list endpoint has no role facet we
# can rely on across tenants, so an unfiltered walk sees the first 100 postings
# of a 2,744-posting board - at Micron or a retail bank those are mostly not
# engineering. DBS returned 0 usable jobs for exactly this reason. Bias the
# search instead; override per company with a `search:` key in companies.yaml.
DEFAULT_SEARCH = "engineer"

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json",
    # Workday returns HTML to a client that does not look like a browser.
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0 Safari/537.36",
}


def parse_token(token):
    """'nvidia.wd5/NVIDIAExternalCareerSite' -> (host, tenant, site).

    The host carries the Workday pod number ('wd1'..'wd103') and cannot be
    derived from the tenant, so it has to be configured.
    """
    host, _, site = (token or "").partition("/")
    if not host or not site:
        raise ValueError(
            f"workday token must be '<tenant>.<pod>/<site>', got {token!r}")
    tenant = host.split(".")[0]
    return host, tenant, site


def _request(client, method, url, sleep=time.sleep, **kwargs):
    """One request, retrying only on 429 and 5xx, with exponential backoff.

    A 404 means the site name is wrong and retrying cannot help, so only the
    statuses that represent "busy, try later" are retried.
    """
    delay = BACKOFF
    for attempt in range(RETRIES):
        response = client.request(method, url, headers=HEADERS, **kwargs)
        if response.status_code == 429 or response.status_code >= 500:
            if attempt == RETRIES - 1:
                break
            retry_after = response.headers.get("Retry-After")
            sleep(float(retry_after) if (retry_after or "").isdigit() else delay)
            delay *= BACKOFF
            continue
        response.raise_for_status()
        return response
    response.raise_for_status()
    return response


def list_postings(client, token, search="", max_pages=MAX_PAGES, sleep=time.sleep):
    host, tenant, site = parse_token(token)
    url = LIST_URL.format(host=host, tenant=tenant, site=site)
    out = []
    for page in range(max_pages):
        payload = {"appliedFacets": {}, "limit": PAGE,
                   "offset": page * PAGE, "searchText": search}
        if page:
            sleep(PAUSE)
        response = _request(client, "POST", url, sleep=sleep, json=payload)
        body = response.json()
        postings = body.get("jobPostings") or []
        out.extend(postings)
        if len(out) >= (body.get("total") or 0) or len(postings) < PAGE:
            break
    return out


def fetch_detail(client, token, path, sleep=time.sleep):
    host, tenant, site = parse_token(token)
    url = DETAIL_URL.format(host=host, tenant=tenant, site=site, path=path)
    return _request(client, "GET", url, sleep=sleep).json().get("jobPostingInfo") or {}


MULTI_LOCATION_RE = re.compile(r"^\d+\s+locations?$", re.I)
INDIA_RE = re.compile(r"\b(india|ind|bengaluru|bangalore|hyderabad|pune|chennai|"
                      r"mumbai|gurgaon|gurugram|noida|delhi|kolkata)\b", re.I)
REMOTE_RE = re.compile(r"\bremote\b", re.I)


def _worth_a_detail_call(title, locations_text=""):
    """Gate on what the LIST endpoint already told us, before spending a request.

    Each surviving posting costs one detail call plus a pacing pause, so on a
    2,744-posting board like Micron the difference between filtering here and
    filtering afterwards is tens of minutes per run.

    Location is only decided here when the list is unambiguous. Workday collapses
    multi-site roles to "2 Locations", which hides an India site behind a foreign
    one, so those still get read in full rather than guessed about.
    """
    if not (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)):
        return False
    location = (locations_text or "").strip()
    if not location or MULTI_LOCATION_RE.match(location):
        return True
    return bool(INDIA_RE.search(location) or REMOTE_RE.search(location))


def job_path(url):
    """'https://x.wd1.myworkdayjobs.com/en-US/Site/job/Pune/Title_R1' -> '/job/Pune/Title_R1',
    the list endpoint's externalPath for the same posting."""
    path = urlparse(url or "").path
    at = path.find("/job/")
    return path[at:] if at >= 0 else ""


def _known(company):
    """This board's postings already stored with a description, by board path.

    A posting stays listed for weeks, and re-reading its description on every
    run was most of the traffic: 324 detail calls on 2026-11-30, the day 13 of
    48 boards were lost to 429. A stored posting that is still listed is still
    open, so it is reused as stored and costs no request.
    """
    from .. import db
    conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM jobs WHERE source = 'workday' AND company = ?"
                            " AND COALESCE(jd_text, '') <> ''", (company,)).fetchall()
    finally:
        conn.close()
    return {job_path(r["url"]): Job(source="workday", source_id=r["source_id"],
                                    company=r["company"], title=r["title"], url=r["url"],
                                    location=r["location"], posted_at=r["posted_at"],
                                    jd_text=r["jd_text"])
            for r in rows if job_path(r["url"])}


def fetch(token, company, search=None, client=None, sleep=time.sleep, known=None):
    search = DEFAULT_SEARCH if search is None else search
    owned = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        postings = list_postings(client, token, search, sleep=sleep)
        known = _known(company) if known is None else known
        jobs, details = [], 0
        for posting in postings:
            title = posting.get("title") or ""
            path = posting.get("externalPath") or ""
            if not path or not _worth_a_detail_call(title,
                                                    posting.get("locationsText")):
                continue
            if job_path(path) in known:
                jobs.append(known[job_path(path)])
                continue
            if details >= MAX_DETAILS:
                continue         # later postings may still be stored ones
            try:
                if details:
                    sleep(PAUSE)
                info = fetch_detail(client, token, path, sleep=sleep)
            except httpx.HTTPError:
                continue
            details += 1
            if info.get("canApply") is False:
                continue
            country = (info.get("country") or {}).get("descriptor") or ""
            location = info.get("location") or posting.get("locationsText") or ""
            if country and country.lower() not in location.lower():
                location = f"{location}, {country}".strip(", ")
            jobs.append(Job(
                source="workday",
                source_id=str(info.get("id") or info.get("jobReqId") or path),
                company=company,
                title=info.get("title") or title,
                location=location or None,
                url=info.get("externalUrl") or "",
                # startDate is a real ISO date; postedOn is only "30+ Days Ago".
                posted_at=(info.get("startDate") or "")[:10] or None,
                jd_text=strip_html(info.get("jobDescription")),
            ))
        return jobs
    finally:
        if owned:
            client.close()
