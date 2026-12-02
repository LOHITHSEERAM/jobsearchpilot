from pathlib import Path

from pilot import applicant
from pilot.sources import linkedin

FIXTURE = (Path(__file__).parent / "fixtures" / "linkedin_cards.html").read_text()


def test_parse_cards_finds_jobs():
    assert len(linkedin.parse_cards(FIXTURE)) >= 3


def test_parse_cards_sets_source_and_fields():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source == "linkedin"
        assert job.url.startswith("http")
        assert job.title
        assert job.company
        assert job.location


def test_parse_cards_reads_iso_date_from_time_element():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.posted_at is None or len(job.posted_at) == 10


def test_parse_cards_strips_tracking_parameters_from_urls():
    for job in linkedin.parse_cards(FIXTURE):
        assert "?" not in job.url
        assert "trackingId" not in job.url


def test_source_id_is_the_numeric_posting_id():
    for job in linkedin.parse_cards(FIXTURE):
        assert job.source_id.isdigit(), job.source_id


def test_source_id_extraction_handles_tracking_parameters():
    url = "https://in.linkedin.com/jobs/view/senior-backend-engineer-at-acme-4123456789?refId=xyz&trk=abc"
    assert linkedin.job_id(url) == "4123456789"


def test_source_id_extraction_handles_encoded_titles():
    url = "https://in.linkedin.com/jobs/view/sr-software-engineer-%E2%80%93-backend-nodejs-at-renesas-electronics-4436488460"
    assert linkedin.job_id(url) == "4436488460"


def test_parse_cards_leaves_jd_text_empty_for_the_first_pass():
    assert all(not job.jd_text for job in linkedin.parse_cards(FIXTURE))


def test_parse_cards_on_empty_html_returns_nothing():
    assert linkedin.parse_cards("<html><body></body></html>") == []


def test_parse_jd_extracts_description_text():
    html = ('<html><body><div class="show-more-less-html__markup">'
            '<p>Own the ledger service.</p><p>Kafka and Kubernetes.</p>'
            '</div></body></html>')
    text = linkedin.parse_jd(html)
    assert "Own the ledger service." in text
    assert "Kafka and Kubernetes." in text


def test_parse_jd_returns_empty_when_description_is_missing():
    assert linkedin.parse_jd("<html><body></body></html>") == ""


# --- coverage: the budget, not LinkedIn, was the constraint ----------------

def test_searches_are_the_candidates_keywords_url_encoded():
    """applicant.yaml search.keywords, so a candidate whose specialty a generic
    backend search never reaches ("AI Platform Engineer") can name it."""
    assert linkedin.search_keywords(applicant.settings()) == [
        "Senior%20Backend%20Engineer", "AI%20Platform%20Engineer", "SDE%203"]


def test_without_keywords_the_search_uses_generic_titles():
    assert linkedin.search_keywords({}) == [
        k.replace(" ", "%20") for k in applicant.DEFAULT_KEYWORDS]


def test_searches_stay_in_the_candidates_cities():
    """One search per accepted city, then "India" for remote roles. Bangalore
    and Bengaluru are one city: a second search would spend budget on the same
    jobs, and a search in a city the candidate does not accept finds jobs the
    apply step will refuse (Hyderabad, until 2026-11-28)."""
    facts = {"address": {"city": "Bengaluru", "state": "Karnataka", "country": "India"},
             "location": {"accepted_cities": ["Bengaluru", "Bangalore"]}}
    assert linkedin.search_locations(facts) == ["Bengaluru%2C%20Karnataka%2C%20India", "India"]
    facts["location"]["accepted_cities"] = ["Pune", "Bangalore"]
    assert linkedin.search_locations(facts) == [
        "Pune%2C%20India", "Bengaluru%2C%20Karnataka%2C%20India", "India"]


def test_budget_default_is_large_enough_for_the_search_grid():
    """search pages = keywords x locations x pages. If the budget cannot cover
    that plus a description each, the source silently truncates. Fourteen
    keywords and one city is the largest grid in use (2026-12-02)."""
    facts = {"search": {"keywords": [f"title {i}" for i in range(14)]},
             "location": {"accepted_cities": ["Bengaluru"]}}
    grid = len(linkedin.search_keywords(facts)) * len(linkedin.search_locations(facts)) * 2
    assert linkedin._default_budget() > grid


def test_budget_is_configurable(monkeypatch):
    monkeypatch.setenv("PILOT_LINKEDIN_BUDGET", "77")
    assert linkedin._default_budget() == 77
    monkeypatch.setenv("PILOT_LINKEDIN_BUDGET", "many")
    assert linkedin._default_budget() == 320


def test_duplicate_cards_across_keywords_are_not_fetched_twice():
    """The same posting comes back under several keywords, and a duplicate
    description costs a page of budget."""
    card = ('<li><a class="base-card__full-link" href="https://x/jobs/view/123456">a</a>'
            '<h3 class="base-search-card__title">Senior Backend Engineer</h3>'
            '<h4 class="base-search-card__subtitle">Acme</h4></li>')
    jobs = linkedin.parse_cards(f"<ul>{card}{card}</ul>")
    assert len(jobs) == 2, "parse_cards itself should not dedupe"
    assert len({j.source_id for j in jobs}) == 1, "same posting id"


# --- one bad request must not lose the whole harvest -----------------------

# Distinct titles: apply_rules de-dupes on (company, title), so identical
# cards collapse to one and the budget/timeout behaviour never gets exercised.
CARD = ('<li><a class="base-card__full-link" href="https://x/jobs/view/{i}">a</a>'
        '<h3 class="base-search-card__title">Senior Backend Engineer {i}</h3>'
        '<h4 class="base-search-card__subtitle">Acme</h4>'
        '<span class="job-search-card__location">Bengaluru, India</span>'
        '<time datetime="2026-11-22"></time></li>')
JD_PAGE = '<div class="description__text">Kafka and Kubernetes at scale.</div>'


# Bind the real class before any test patches linkedin.httpx.Client, or the
# helper recurses into its own replacement.
import httpx as _httpx
_REAL_CLIENT = _httpx.Client


def _client(handler):
    return _REAL_CLIENT(transport=_httpx.MockTransport(handler))


def test_a_timed_out_description_costs_one_job_not_the_run(monkeypatch):
    """Regression: a single httpx.ReadTimeout propagated out of fetch() and
    discarded all 196 jobs the search phase had already found."""
    import httpx
    monkeypatch.setattr(linkedin, "_delay", lambda: None)
    monkeypatch.setattr(linkedin, "search_keywords", lambda facts: ["a"])
    monkeypatch.setattr(linkedin, "search_locations", lambda facts: ["b"])
    seen = {"n": 0}

    def handler(request):
        if "seeMoreJobPostings" in str(request.url):
            return httpx.Response(200, text="<ul>" + "".join(
                CARD.format(i=100000 + i) for i in range(3)) + "</ul>")
        seen["n"] += 1
        if seen["n"] == 1:
            raise httpx.ReadTimeout("boom")
        return httpx.Response(200, text=JD_PAGE)

    monkeypatch.setattr(linkedin.httpx, "Client",
                        lambda **kw: _client(handler))
    jobs = linkedin.fetch(max_pages=1)
    assert len(jobs) == 2, "a timeout should drop one job, not all of them"


def test_a_failing_search_page_does_not_end_the_run(monkeypatch):
    import httpx
    monkeypatch.setattr(linkedin, "_delay", lambda: None)
    monkeypatch.setattr(linkedin, "search_keywords", lambda facts: ["a", "b"])
    monkeypatch.setattr(linkedin, "search_locations", lambda facts: ["c"])
    calls = {"n": 0}

    def handler(request):
        if "seeMoreJobPostings" in str(request.url):
            calls["n"] += 1
            if calls["n"] == 1:
                raise httpx.ConnectError("boom")
            return httpx.Response(200, text="<ul>" + CARD.format(i=200001) + "</ul>")
        return httpx.Response(200, text=JD_PAGE)

    monkeypatch.setattr(linkedin.httpx, "Client", lambda **kw: _client(handler))
    assert len(linkedin.fetch(max_pages=1)) == 1


def test_budget_truncation_is_reported_not_silent(monkeypatch):
    import httpx
    monkeypatch.setattr(linkedin, "_delay", lambda: None)
    monkeypatch.setattr(linkedin, "search_keywords", lambda facts: ["a"])
    monkeypatch.setattr(linkedin, "search_locations", lambda facts: ["b"])

    def handler(request):
        if "seeMoreJobPostings" in str(request.url):
            return httpx.Response(200, text="<ul>" + "".join(
                CARD.format(i=300000 + i) for i in range(5)) + "</ul>")
        return httpx.Response(200, text=JD_PAGE)

    monkeypatch.setattr(linkedin.httpx, "Client", lambda **kw: _client(handler))
    lines = []
    linkedin.fetch(max_pages=1, budget_limit=3, log=lines.append)
    assert any("NOT fetched" in l for l in lines), lines
