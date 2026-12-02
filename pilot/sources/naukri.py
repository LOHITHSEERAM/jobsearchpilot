"""Naukri jobs, read through the pilot's own logged-in Chrome.

Naukri answers plain HTTP clients and headless Chrome with 403 (Akamai), and each
search request carries an `nkparam` token minted by its own page script. So this
source opens Naukri's own pages in the pilot's Chrome (pilot.chrome, logged in
once with `pilot login`) and keeps the JSON those pages fetch:

  /jobapi/v3/search              one search results page (20 listings)
  /recommendapi/.../combined     Naukri's recommendations for the logged-in profile
  /jobapi/v4/job/<id>            one job's full description

Only "Quick apply" listings are kept: those are applied to on Naukri itself. A
listing that applies on the company's own site (or on Hirist) is someone else's
form, and most of those employers are on the boards already ingested.

Automating Naukri is against its terms of use. Sai chose that risk for Naukri and
Instahyre on 2026-11-27 (not for LinkedIn). Keep the footprint human: a few
searches and at most DETAIL_BUDGET job pages a run, with pauses between pages.

Naukri's API refuses plain clients with "recaptcha required", which is why this
was once left out entirely. Nothing here gets past a challenge: the pages are the
ones Naukri serves his logged-in browser, and the moment one shows a captcha or
"Access Denied" the source stops for the run. A challenge is never solved.
"""
import os
import random
import re
import time
from datetime import date, datetime, timedelta, timezone

from .. import applicant
from ..models import Job
from .greenhouse import strip_html

# Naukri's URL spelling of a city, where it is not the usual one.
CITY_SLUGS = {"bengaluru": "bangalore", "gurugram": "gurgaon"}
JOB_AGE_DAYS = 7
BASE = "https://www.naukri.com"
SEARCH_URL = BASE + "/{slug}-jobs-in-{city}?experience={years}&jobAge={days}"
RECOMMENDED_URL = BASE + "/mnjuser/recommendedjobs"
DETAIL_BUDGET = int(os.getenv("PILOT_NAUKRI_BUDGET", "70"))
QUICK_APPLY = "quickApply"
IST = timezone(timedelta(hours=5, minutes=30))   # Naukri's own calendar
FULL = "SOURCE: Naukri posting."
SUMMARY = ("SOURCE: Naukri listing summary. The full description could not be read, so "
           "judge this on the title, skills and summary below, and note the limited detail "
           "in your gaps.")


# --- pure: Naukri's JSON to jobs --------------------------------------------

def _entries(payload):
    if not isinstance(payload, dict):
        return []
    if isinstance(payload.get("jobDetails"), list):
        return payload["jobDetails"]
    clusters = payload.get("recommendedClusters")
    if isinstance(clusters, dict) and isinstance(clusters.get("jobDetails"), list):
        return clusters["jobDetails"]
    return []


def _day(epoch_ms):
    try:
        return datetime.fromtimestamp(int(epoch_ms) / 1000, tz=IST).date().isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def listing(entry):
    labels = {p.get("type"): p.get("label") for p in entry.get("placeholders") or []
              if isinstance(p, dict)}
    path = entry.get("jdURL") or ""
    return {
        "job_id": str(entry.get("jobId") or ""),
        "title": (entry.get("title") or "").strip(),
        "company": (entry.get("companyName") or "").strip() or "Unknown",
        "location": labels.get("location") or "",
        "experience": labels.get("experience") or "",
        "salary": labels.get("salary") or "",
        "url": path if path.startswith("http") else BASE + path,
        "posted_at": _day(entry.get("createdDate")),
        "skills": entry.get("tagsAndSkills") or "",
        "summary": strip_html(entry.get("jobDescription") or ""),
        "quick_apply": entry.get("jobApplyType") == QUICK_APPLY and not entry.get("companyApplyJob"),
        "applied": bool(entry.get("isApplied") or entry.get("applied")),
        "industry": entry.get("industry") or "",
    }


def parse_listings(payload):
    """Listings from a search page or the recommendations payload."""
    items = [listing(entry) for entry in _entries(payload) if isinstance(entry, dict)]
    return [item for item in items if item["job_id"] and item["title"]]


def parse_detail(payload):
    """The parts of /jobapi/v4/job/<id> worth keeping, or None."""
    d = (payload or {}).get("jobDetails") if isinstance(payload, dict) else None
    if not isinstance(d, dict) or not d.get("description"):
        return None
    groups = (d.get("keySkills") or {}).values()
    skills = [s.get("label") for group in groups if isinstance(group, list)
              for s in group if isinstance(s, dict) and s.get("label")]
    return {
        "description": strip_html(d.get("description")),
        "skills": skills,
        "min_years": d.get("minimumExperience"),
        "max_years": d.get("maximumExperience"),
        "locations": [loc.get("label") for loc in d.get("locations") or []
                      if isinstance(loc, dict) and loc.get("label")],
        "salary": (d.get("salaryDetail") or {}).get("label") or "",
        "employment": d.get("employmentType") or "",
        "quick_apply": d.get("jobApplyType") == QUICK_APPLY and not d.get("hideApplyButton"),
        "posted_at": (d.get("createdDate") or "")[:10] or None,
        "industry": d.get("industry") or "",
        "consultant": bool(d.get("consultant")),
    }


def company_lines(item, detail=None):
    """What Naukri says about the employer, in the form filter.company_ok reads."""
    detail = detail or {}
    lines = []
    industry = detail.get("industry") or item.get("industry")
    if industry:
        lines.append(f"Industry: {industry}")
    if detail.get("consultant"):
        lines.append("Posted by: a recruitment consultant, for a client")
    return lines


def describe(item, detail=None):
    detail = detail or {}
    years = ""
    if detail.get("min_years") is not None and detail.get("max_years") is not None:
        years = f"{detail['min_years']}-{detail['max_years']} years"
    lines = [FULL if detail.get("description") else SUMMARY, "",
             f"Role: {item['title']}",
             f"Company: {item['company']}",
             f"Locations: {', '.join(detail.get('locations') or []) or item['location'] or 'unspecified'}",
             f"Experience required: {years or item['experience'] or 'unspecified'}"]
    if detail.get("salary") or item.get("salary"):
        lines.append(f"Salary: {detail.get('salary') or item['salary']}")
    if detail.get("employment"):
        lines.append(f"Employment: {detail['employment']}")
    lines += company_lines(item, detail)
    skills = ", ".join(detail.get("skills") or []) or item.get("skills")
    if skills:
        lines.append(f"Key skills: {skills}")
    lines += ["", detail.get("description") or item.get("summary") or ""]
    return "\n".join(lines).strip()


def to_job(item, detail=None):
    detail = detail or {}
    return Job(source="naukri", source_id=item["job_id"], company=item["company"],
               title=item["title"], url=item["url"],
               location=", ".join(detail.get("locations") or []) or item["location"] or None,
               posted_at=detail.get("posted_at") or item["posted_at"],
               jd_text=describe(item, detail))


# --- the browser -------------------------------------------------------------

def _pause(lo=2.0, hi=5.0):
    time.sleep(random.uniform(lo, hi))


class Challenged(RuntimeError):
    """Naukri showed a captcha or refused the browser: stop, never solve it."""


def _challenged(page):
    from ..ats import common
    try:
        title = page.title()
    except Exception:
        title = ""
    return common.captcha_visible(page) or "access denied" in title.lower()


def _capture(page, url, wanted, wait_ms=7000):
    """Open `url`; the JSON bodies of the page's own requests whose URL has `wanted`."""
    bodies = []

    def keep(response):
        if wanted in response.url and response.request.resource_type in ("xhr", "fetch"):
            try:
                bodies.append(response.json())
            except Exception:
                pass

    page.on("response", keep)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(wait_ms)
    finally:
        page.remove_listener("response", keep)
    if _challenged(page):
        raise Challenged(f"Naukri challenged the browser at {url[:80]}; stopped, not solved")
    return bodies


def _known():
    """Naukri postings already stored with a full description: reused as they are,
    so the content hash (and therefore the score) stays put."""
    from .. import db
    conn = db.connect()
    try:
        rows = conn.execute("SELECT * FROM jobs WHERE source = 'naukri' AND jd_text LIKE ?",
                            (FULL + "%",)).fetchall()
    finally:
        conn.close()
    return {r["source_id"]: Job(source="naukri", source_id=r["source_id"], company=r["company"],
                                title=r["title"], url=r["url"], location=r["location"],
                                posted_at=r["posted_at"], jd_text=r["jd_text"]) for r in rows}


def search_terms(facts):
    """applicant.yaml search.keywords, as Naukri searches them (shared with LinkedIn)."""
    return [keyword.lower() for keyword in applicant.search_keywords(facts)]


def search_cities(facts):
    """Each accepted city once, as the slug in Naukri's search URL."""
    return [CITY_SLUGS.get(city.lower(), re.sub(r"\s+", "-", city.lower()))
            for city in applicant.search_cities(facts)]


def _years():
    try:
        from .. import applicant
        return int((applicant.load().get("work") or {}).get("total_years") or 7)
    except Exception:
        return 7


def fetch(log=print, context=None):
    from ..filter import apply_rules

    play = None
    if context is None:
        from playwright.sync_api import sync_playwright

        from .. import chrome
        if chrome.in_use():
            raise RuntimeError("the pilot's Chrome window is open; close it and run again")
        play = sync_playwright().start()
        # Headed on purpose: Naukri serves headless Chrome a 403.
        context = chrome.launch(play, headless=False)
    page = context.new_page()
    try:
        items, logged_out = {}, False
        years, facts = _years(), applicant.settings()
        for city in search_cities(facts):
            for keyword in search_terms(facts):
                url = SEARCH_URL.format(slug=keyword.replace(" ", "-"), city=city, years=years,
                                        days=JOB_AGE_DAYS)
                for body in _capture(page, url, "/jobapi/v3/search"):
                    logged_out |= body.get("isLoggedIn") is False
                    for item in parse_listings(body):
                        items.setdefault(item["job_id"], item)
                _pause()
        for body in _capture(page, RECOMMENDED_URL, "/recommendapi/"):
            for item in parse_listings(body):
                items.setdefault(item["job_id"], item)
        if logged_out or "login" in page.url:
            log("  naukri: logged out, so no recommendations; run `uv run pilot login`")

        quick = [i for i in items.values() if i["quick_apply"] and not i["applied"]]
        survivors, _ = apply_rules([to_job(i) for i in quick], date.today())
        wanted = {job.source_id for job in survivors}
        known = _known()
        jobs, missed, budget = [], 0, DETAIL_BUDGET
        for item in quick:
            if item["job_id"] not in wanted:
                continue
            if item["job_id"] in known:
                jobs.append(known[item["job_id"]])
                continue
            if budget <= 0:
                missed += 1          # read on a later run, never stored half-described
                continue
            budget -= 1
            bodies = _capture(page, item["url"], "/jobapi/v4/job/", wait_ms=4000)
            detail = next((d for d in map(parse_detail, bodies) if d), None)
            if detail is None:
                missed += 1
            elif detail["quick_apply"]:
                jobs.append(to_job(item, detail))
            _pause()
        log(f"  naukri: {len(items)} listings, {len(quick)} quick-apply, {len(wanted)} pass the "
            f"filter, {len(jobs)} kept" + (f", {missed} left for the next run" if missed else ""))
        return jobs
    finally:
        try:
            page.close()
        finally:
            if play is not None:
                context.close()
                play.stop()
