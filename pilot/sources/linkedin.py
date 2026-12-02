import os
import random
import re
import time
from datetime import date

import httpx
from lxml import html as lxml_html

from ..models import Job

SEARCH_URL = (
    "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
    "?keywords={keywords}&location={location}&f_TPR=r604800&start={start}"
)
VIEW_URL = "https://in.linkedin.com/jobs/view/{job_id}"

# LinkedIn is the only source that surfaces companies we hold no ATS token for -
# a run on 2026-11-23 returned Scapia, Moody's, Nexthink, HotelHub, CrashPlan and
# Accompany Health, none of them in companies.yaml. Two keywords and two cities
# was the binding constraint on that, not LinkedIn itself.
#
# The AI-platform terms matter most: that intersection is where he is scarce
# rather than merely qualified, and those roles are titled inconsistently
# ("AI Platform Engineer", "Agent Infrastructure", "LLMOps") so a generic
# backend search never reaches them.
KEYWORDS = [
    "Senior%20Backend%20Engineer",
    "Staff%20Software%20Engineer",
    "Senior%20Software%20Engineer%20Java",
    "Platform%20Engineer",
    "AI%20Platform%20Engineer",
    "Agent%20Infrastructure%20Engineer",
    "Distributed%20Systems%20Engineer",
    # Added 2026-11-30, when he asked for more jobs: the titles Indian postings
    # actually use, which the English-style titles above miss.
    "Senior%20Software%20Engineer",
    "Backend%20Developer",
    "SDE%203",
    "Senior%20Java%20Developer",
    "Lead%20Software%20Engineer",
    "Member%20of%20Technical%20Staff",
    "AI%20Engineer",
]
# Bengaluru only (his rule since 2026-11-28; the apply step already refuses other
# cities). "India" stays for remote-in-India roles. Hyderabad was a third of the
# search grid spent on jobs he would never be sent.
LOCATIONS = [
    "Bengaluru%2C%20Karnataka%2C%20India",
    "India",
]

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

TITLE_SEL = ".//h3[contains(@class,'base-search-card__title')]"
COMPANY_SEL = ".//h4[contains(@class,'base-search-card__subtitle')]"
LOCATION_SEL = ".//span[contains(@class,'job-search-card__location')]"
LINK_SEL = ".//a[contains(@class,'base-card__full-link')]"
JD_SEL = ("//div[contains(@class,'show-more-less-html__markup')]"
          " | //div[contains(@class,'description__text')]")

ID_RE = re.compile(r"(\d{6,})\D*$")


def job_id(url):
    match = ID_RE.search((url or "").split("?")[0])
    return match.group(1) if match else ""


def _text(node, xpath):
    found = node.xpath(xpath)
    return found[0].text_content().strip() if found else ""


def parse_cards(page_html):
    tree = lxml_html.fromstring(page_html)
    jobs = []
    for card in tree.xpath("//li"):
        links = card.xpath(LINK_SEL)
        if not links:
            continue
        url = (links[0].get("href") or "").split("?")[0]
        identifier = job_id(url)
        if not identifier:
            continue
        stamps = card.xpath(".//time")
        jobs.append(Job(
            source="linkedin",
            source_id=identifier,
            company=_text(card, COMPANY_SEL) or "Unknown",
            title=_text(card, TITLE_SEL),
            location=_text(card, LOCATION_SEL) or None,
            url=url,
            posted_at=(stamps[0].get("datetime") if stamps else None),
            jd_text=None,
        ))
    return jobs


def parse_jd(page_html):
    tree = lxml_html.fromstring(page_html)
    found = tree.xpath(JD_SEL)
    if not found:
        return ""
    text = re.sub(r"[ \t]+", " ", found[0].text_content())
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _delay():
    time.sleep(random.uniform(1.5, 4.0))


def _default_budget():
    try:
        return int(os.getenv("PILOT_LINKEDIN_BUDGET", "320"))
    except ValueError:
        return 320


def fetch(max_pages=2, budget_limit=None, log=None):
    """Search LinkedIn's public guest endpoint and return jobs with descriptions.

    The budget is a page count, shared between search pages and job-description
    pages, and the search half is spent first. The old default of 40 left only
    32 pages for descriptions, which capped the source at ~28 jobs however many
    keywords were configured - the cap, not LinkedIn, was the reason so few
    companies showed up.

    Requests keep their randomised 1.5-4s spacing. This is LinkedIn's
    logged-out endpoint and the point is to read it at a human rate, not to
    out-run it; a bigger budget means a longer run, not a faster one.
    """
    from ..filter import apply_rules
    from .browser import PageBudget

    budget = PageBudget(budget_limit or _default_budget())
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"}
    seen, cards = set(), []

    with httpx.Client(headers=headers, timeout=25.0, follow_redirects=True) as client:
        for keywords in KEYWORDS:
            for location in LOCATIONS:
                for index in range(max_pages):
                    if budget.remaining <= 0:
                        break
                    budget.spend()
                    url = SEARCH_URL.format(keywords=keywords, location=location,
                                            start=index * 25)
                    try:
                        response = client.get(url)
                    except httpx.HTTPError:
                        _delay()
                        continue
                    _delay()
                    if response.status_code != 200:
                        continue
                    for job in parse_cards(response.text):
                        # The same posting comes back under several keywords, and
                        # a duplicate description costs a page of budget.
                        if job.source_id in seen:
                            continue
                        seen.add(job.source_id)
                        cards.append(job)

        survivors, _ = apply_rules(cards, date.today())
        if log:
            log(f"  linkedin: {len(cards)} unique cards, {len(survivors)} pass the "
                f"filter, {budget.remaining} pages left for descriptions")
        truncated = max(0, len(survivors) - budget.remaining)
        failed = 0
        for job in survivors:
            if budget.remaining <= 0:
                break
            budget.spend()
            # One slow description must cost one job, not the whole run. A
            # single httpx.ReadTimeout here used to propagate out of fetch(),
            # and because cmd_fetch catches per SOURCE, that discarded all 196
            # jobs the search phase had already found.
            try:
                response = client.get(VIEW_URL.format(job_id=job.source_id))
            except httpx.HTTPError:
                failed += 1
                _delay()
                continue
            _delay()
            if response.status_code == 200:
                job.jd_text = parse_jd(response.text)
            else:
                failed += 1

    if log:
        if truncated:
            # Never let a budget cut look like "that is all LinkedIn had".
            log(f"  linkedin: budget exhausted, {truncated} matching jobs NOT "
                f"fetched (raise PILOT_LINKEDIN_BUDGET)")
        if failed:
            log(f"  linkedin: {failed} descriptions failed (timeout or non-200); "
                f"those jobs are dropped, the rest are kept")
    return [j for j in survivors if j.jd_text]
