"""Career sites on Oracle Recruiting Cloud, through its public REST API.

Oracle's own site and JPMorgan Chase's both run on it: 232 and 58 Bengaluru
postings matched "engineer" on 2026-11-30. Two endpoints, no auth:

  GET https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions
      ?onlyData=true&expand=requisitionList
      &finder=findReqs;siteNumber={site},keyword={q},selectedLocationsFacet={loc},
              sortBy=POSTING_DATES_DESC,limit=25,offset=N
    -> {"items": [{"TotalJobsCount": N, "requisitionList": [{Id, Title,
                                                              PrimaryLocation, PostedDate}]}]}
  GET .../recruitingCEJobRequisitionDetails?expand=all&onlyData=true
      &finder=ById;Id="{id}",siteNumber={site}
    -> {"items": [{ExternalDescriptionStr, ExternalResponsibilitiesStr,
                   ExternalQualificationsStr (HTML)}]}

A plain `location=` term does not filter; the location has to be the numeric
facet id, read once from the site's LOCATIONS facet. Token is
"<host>/<siteNumber>/<locationId>". Applying needs an account on each
employer's site, so these jobs go on his own list.
"""
import time

import httpx

from .. import filter as jobfilter
from ..models import Job
from .greenhouse import strip_html

API = "https://{host}/hcmRestApi/resources/latest/"
LIST_PATH = ("recruitingCEJobRequisitions?onlyData=true&expand=requisitionList"
             "&finder=findReqs;siteNumber={site},keyword={keyword},selectedLocationsFacet={location},"
             "sortBy=POSTING_DATES_DESC,limit={limit},offset={offset}")
DETAIL_PATH = ('recruitingCEJobRequisitionDetails?expand=all&onlyData=true'
               '&finder=ById;Id="{id}",siteNumber={site}')
JOB_URL = "https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{id}"
DEFAULT_SEARCH = "engineer"
PAGE = 25
MAX_PAGES = 12
MAX_DETAILS = 40
PAUSE = 1.0
SECTIONS = ("ExternalDescriptionStr", "ExternalResponsibilitiesStr", "ExternalQualificationsStr")
HEADERS = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
           "Accept": "application/json"}


def parse_token(token):
    parts = (token or "").split("/")
    if len(parts) != 3 or not all(parts):
        raise ValueError(f"oraclecloud token must be '<host>/<siteNumber>/<locationId>', got {token!r}")
    return parts


def worth_a_detail_call(requisition):
    title = requisition.get("Title") or ""
    return (jobfilter.function_ok(title) and jobfilter.seniority_ok(title)
            and jobfilter.location_ok(requisition.get("PrimaryLocation") or "", ""))


def describe(detail):
    return "\n\n".join(strip_html(detail.get(key)) for key in SECTIONS if detail.get(key))


def fetch(token, company, search=None, client=None, sleep=time.sleep):
    host, site, location = parse_token(token)
    keyword = (DEFAULT_SEARCH if search is None else search).replace(" ", "%20")
    owned = client is None
    client = client or httpx.Client(headers=HEADERS, timeout=60.0, follow_redirects=True)
    try:
        requisitions = []
        for page in range(MAX_PAGES):
            url = API.format(host=host) + LIST_PATH.format(
                site=site, keyword=keyword, location=location, limit=PAGE, offset=page * PAGE)
            try:
                response = client.get(url)
            except httpx.TimeoutException:
                # The search can take over 40s (Oracle's own site, 2026-11-30);
                # one slow page should cost a retry, not the board.
                sleep(PAUSE)
                response = client.get(url)
            response.raise_for_status()
            body = (response.json().get("items") or [{}])[0]
            batch = body.get("requisitionList") or []
            requisitions.extend(batch)
            if len(batch) < PAGE or len(requisitions) >= (body.get("TotalJobsCount") or 0):
                break
        jobs = []
        for requisition in filter(worth_a_detail_call, requisitions):
            if len(jobs) >= MAX_DETAILS:
                break
            sleep(PAUSE)
            try:
                response = client.get(API.format(host=host) + DETAIL_PATH.format(
                    id=requisition["Id"], site=site))
                response.raise_for_status()
                detail = (response.json().get("items") or [{}])[0]
            except (httpx.HTTPError, ValueError):
                continue
            if not describe(detail):
                continue          # nothing to score on
            jobs.append(Job(
                source="oraclecloud",
                source_id=str(requisition["Id"]),
                company=company,
                title=requisition.get("Title") or "",
                location=requisition.get("PrimaryLocation") or None,
                url=JOB_URL.format(host=host, site=site, id=requisition["Id"]),
                posted_at=(requisition.get("PostedDate") or "")[:10] or None,
                jd_text=describe(detail),
            ))
        return jobs
    finally:
        if owned:
            client.close()
