"""Career sites run on Eightfold, through the JSON behind their search page.

Microsoft moved its careers site to Eightfold (apply.careers.microsoft.com);
52 "software engineer" openings matched Bengaluru on 2026-11-30.

  GET https://{host}/api/pcsx/search?domain={domain}&query=..&location=..&start=N
    -> {"data": {"count": N, "positions": [{id, name, locations, postedTs}]}}
  GET https://{host}/api/pcsx/position_details?position_id={id}&domain={domain}
    -> {"data": {jobDescription (HTML), publicUrl, ...}}

Ten results a page, no description in the list. The host answers 429 after a
handful of quick requests (observed 2026-11-30), so every call is paced and a
429 is waited out, like the Workday source. Token is "<host>/<domain>".
Applying needs a login on the employer's site, so these jobs go on the
apply-yourself list. The search location is the first city in applicant.yaml
location.accepted_cities.
"""
import time
from datetime import datetime, timezone

import httpx

from .. import applicant, filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

SEARCH_URL = "https://{host}/api/pcsx/search"
DETAIL_URL = "https://{host}/api/pcsx/position_details"
DEFAULT_SEARCH = "engineer"
PAGE = 10
MAX_PAGES = 15
MAX_DETAILS = 40
PAUSE = 2.5
RETRIES = 3
BACKOFF = 20.0
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}


def parse_token(token):
    host, _, domain = (token or "").partition("/")
    if not host or not domain:
        raise ValueError(f"eightfold token must be '<host>/<domain>', got {token!r}")
    return host, domain


def _get(client, url, params, sleep):
    delay = BACKOFF
    for attempt in range(RETRIES):
        response = client.get(url, params=params)
        if response.status_code == 429 and attempt < RETRIES - 1:
            sleep(delay)
            delay *= 2
            continue
        response.raise_for_status()
        return response.json().get("data") or {}


def iso_day(stamp):
    try:
        return datetime.fromtimestamp(int(stamp), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def worth_a_detail_call(position):
    title = position.get("name") or ""
    place = "; ".join(position.get("locations") or [])
    return (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)
            and jobfilter.location_ok(place, ""))


def search_location(facts):
    """The first accepted city as a place Eightfold geocodes, else all of India."""
    places = applicant.search_places(facts)
    return places[0] if places else "India"


def fetch(token, company, search=None, client=None, sleep=time.sleep):
    host, domain = parse_token(token)
    query = DEFAULT_SEARCH if search is None else search
    location = search_location(applicant.settings())
    owned = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=30.0, follow_redirects=True)
    try:
        positions = []
        for page in range(MAX_PAGES):
            if page:
                sleep(PAUSE)
            data = _get(client, SEARCH_URL.format(host=host),
                        {"domain": domain, "query": query, "location": location,
                         "start": page * PAGE, "sort_by": "timestamp"}, sleep)
            batch = data.get("positions") or []
            positions.extend(batch)
            if len(batch) < PAGE or len(positions) >= (data.get("count") or 0):
                break
        jobs = []
        for position in filter(worth_a_detail_call, positions):
            if len(jobs) >= MAX_DETAILS:
                break
            sleep(PAUSE)
            try:
                detail = _get(client, DETAIL_URL.format(host=host),
                              {"position_id": position["id"], "domain": domain, "hl": "en"}, sleep)
            except (httpx.HTTPError, ValueError):
                continue
            jobs.append(Job(
                source="eightfold",
                source_id=str(position["id"]),
                company=company,
                title=position.get("name") or "",
                location="; ".join(position.get("locations") or []) or None,
                url=detail.get("publicUrl") or f"https://{host}{position.get('positionUrl') or ''}",
                posted_at=iso_day(position.get("postedTs")),
                jd_text=strip_html(detail.get("jobDescription")),
            ))
        return jobs
    finally:
        if owned:
            client.close()
