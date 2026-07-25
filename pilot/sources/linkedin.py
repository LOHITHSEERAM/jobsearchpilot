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

KEYWORDS = ["Senior%20Backend%20Engineer", "Staff%20Software%20Engineer"]
LOCATIONS = [
    "Bengaluru%2C%20Karnataka%2C%20India",
    "Hyderabad%2C%20Telangana%2C%20India",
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


def fetch(max_pages=2, budget_limit=40):
    from ..filter import apply_rules
    from .browser import PageBudget

    budget = PageBudget(budget_limit)
    cards = []
    headers = {"User-Agent": USER_AGENT, "Accept-Language": "en-IN,en;q=0.9"}

    with httpx.Client(headers=headers, timeout=25.0, follow_redirects=True) as client:
        for keywords in KEYWORDS:
            for location in LOCATIONS:
                for index in range(max_pages):
                    if budget.remaining <= 0:
                        break
                    budget.spend()
                    url = SEARCH_URL.format(keywords=keywords, location=location,
                                            start=index * 25)
                    response = client.get(url)
                    _delay()
                    if response.status_code != 200:
                        continue
                    cards.extend(parse_cards(response.text))

        survivors, _ = apply_rules(cards, date.today())
        for job in survivors:
            if budget.remaining <= 0:
                break
            budget.spend()
            response = client.get(VIEW_URL.format(job_id=job.source_id))
            _delay()
            if response.status_code == 200:
                job.jd_text = parse_jd(response.text)

    return [j for j in survivors if j.jd_text]
