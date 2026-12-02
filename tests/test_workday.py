"""Workday CXS source. Fixtures mirror the live payload shapes measured
2026-11-22 against nvidia.wd5/NVIDIAExternalCareerSite."""

import httpx
import pytest

from pilot.sources import workday

LIST_PAGE = {
    "total": 2,
    "jobPostings": [
        {"title": "Senior Platform Software Engineer",
         "externalPath": "/job/India-Bengaluru/Senior-Platform-Software-Engineer_JR1",
         "locationsText": "India, Bengaluru", "postedOn": "Posted 30+ Days Ago"},
        {"title": "Senior Product Designer",
         "externalPath": "/job/India-Pune/Senior-Product-Designer_JR2",
         "locationsText": "India, Pune", "postedOn": "Posted Today"},
    ],
}

DETAIL = {
    "jobPostingInfo": {
        "id": "JR1",
        "title": "Senior Platform Software Engineer",
        "jobDescription": "<p>Build <b>Kubernetes</b> platforms.</p><p>Kafka at scale.</p>",
        "location": "India, Bengaluru",
        "country": {"descriptor": "India"},
        "startDate": "2026-11-13",
        "postedOn": "Posted 30+ Days Ago",
        "canApply": True,
        "externalUrl": "https://nvidia.wd5.myworkdayjobs.com/x/job/JR1",
    }
}


@pytest.fixture(autouse=True)
def no_real_pacing(monkeypatch):
    """Pacing is real in production and pointless in a unit test. Tests that
    care about it pass their own `sleep` and assert on what it was called with."""
    monkeypatch.setattr(workday, "PAUSE", 0)


@pytest.fixture(autouse=True)
def nothing_stored(monkeypatch):
    """fetch() reuses postings already in the database; a unit test must never
    read the real pilot.db, so by default nothing is stored."""
    monkeypatch.setattr(workday, "_known", lambda company: {})


def client_returning(detail=DETAIL, list_page=LIST_PAGE):
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json=list_page)
        return httpx.Response(200, json=detail)
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- token parsing ---------------------------------------------------------

def test_parse_token_splits_tenant_pod_and_site():
    host, tenant, site = workday.parse_token("nvidia.wd5/NVIDIAExternalCareerSite")
    assert (host, tenant, site) == ("nvidia.wd5", "nvidia", "NVIDIAExternalCareerSite")


@pytest.mark.parametrize("bad", ["nvidia", "nvidia.wd5", "", "/site", None])
def test_parse_token_rejects_a_token_without_both_parts(bad):
    """The pod number cannot be derived from the tenant, so a half-token is
    unusable and must fail loudly at config load."""
    with pytest.raises(ValueError, match="workday token"):
        workday.parse_token(bad)


# --- fetching ---------------------------------------------------------------

def test_fetch_returns_jobs_with_real_dates_and_stripped_html():
    jobs = workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client_returning())
    assert len(jobs) == 1                       # the designer role is gated out
    job = jobs[0]
    assert job.source == "workday"
    assert job.company == "NVIDIA"
    # startDate, not the relative "Posted 30+ Days Ago" from the list endpoint.
    assert job.posted_at == "2026-11-13"
    assert "<p>" not in job.jd_text
    assert "Kubernetes" in job.jd_text and "Kafka" in job.jd_text


def test_non_engineering_titles_never_cost_a_detail_request():
    """One detail call per posting, so the title gate runs first. A board with
    300 postings must not become 300 requests to keep 10."""
    calls = []

    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json=LIST_PAGE)
        calls.append(str(request.url))
        return httpx.Response(200, json=DETAIL)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client)
    assert len(calls) == 1, "fetched a description for a role the title gate rejects"


def test_closed_postings_are_dropped():
    detail = {"jobPostingInfo": {**DETAIL["jobPostingInfo"], "canApply": False}}
    assert workday.fetch("nvidia.wd5/Site", "NVIDIA",
                         client=client_returning(detail)) == []


def test_country_is_appended_when_missing_from_the_location_string():
    detail = {"jobPostingInfo": {**DETAIL["jobPostingInfo"], "location": "Bengaluru"}}
    jobs = workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client_returning(detail))
    assert jobs[0].location == "Bengaluru, India"


def test_a_failing_detail_call_skips_one_job_rather_than_the_whole_board():
    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json=LIST_PAGE)
        return httpx.Response(500)

    # A 5xx is retried with backoff, so hand it a fake clock.
    client = httpx.Client(transport=httpx.MockTransport(handler))
    assert workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client,
                         sleep=lambda s: None) == []


def test_pagination_stops_at_total():
    pages = []

    def handler(request):
        if request.method == "POST":
            pages.append(request.content)
            return httpx.Response(200, json=LIST_PAGE)
        return httpx.Response(200, json=DETAIL)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client)
    assert len(pages) == 1, "kept paging past the reported total"


# --- integration with the eligibility gate ----------------------------------

def test_workday_jobs_flow_into_the_knockout_gate():
    from pilot import knockout
    job = workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client_returning())[0]
    verdict = knockout.classify(title=job.title, location=job.location,
                                jd_text=job.jd_text)
    assert verdict["verdict"] == knockout.ANSWERABLE
    # Workday exposes no application form, so this must not claim it read one.
    assert verdict["form_was_read"] is False


# --- being a well-behaved client -------------------------------------------

def test_retries_a_429_then_succeeds():
    """Observed live from NVIDIA on 2026-11-22. A run walks many tenants and
    makes one detail request per surviving posting, which is enough to be
    rate-limited."""
    attempts, slept = [], []

    def handler(request):
        attempts.append(request.method)
        if request.method == "POST" and len(attempts) == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json=LIST_PAGE if request.method == "POST" else DETAIL)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    jobs = workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client,
                         sleep=slept.append)
    assert len(jobs) == 1
    assert slept and slept[0] == 1.0, "ignored the server's Retry-After"


def test_gives_up_after_the_retry_budget():
    def handler(request):
        return httpx.Response(429)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client, sleep=lambda s: None)


def test_a_404_is_not_retried():
    """A wrong site name cannot be fixed by waiting."""
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(httpx.HTTPStatusError):
        workday.fetch("nvidia.wd5/WrongSite", "NVIDIA", client=client,
                      sleep=lambda s: None)
    assert len(calls) == 1, "retried a 404"


def test_requests_are_paced():
    slept = []
    workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client_returning(),
                  sleep=slept.append)
    # One list page and one detail call: no pause before the first of each.
    assert all(s == workday.PAUSE for s in slept)


# --- not spending requests on postings we will discard ---------------------

@pytest.mark.parametrize("location,wanted", [
    ("India, Bengaluru", True),
    ("India, Pune", True),
    ("Hyderabad, Telangana", True),
    ("Remote, United States", True),      # 'remote' is ambiguous; read it
    ("2 Locations", True),                # may hide an India site; read it
    ("", True),                           # unknown; read it
    ("USA - Atlanta - Georgia", False),
    ("Israel, Yokneam", False),
    ("Singapore - Central", False),
])
def test_location_gate_decides_only_when_the_list_is_unambiguous(location, wanted):
    assert workday._worth_a_detail_call("Senior Software Engineer", location) is wanted


def test_foreign_single_site_postings_cost_no_detail_request():
    """On a 2,700-posting global board this is tens of minutes per run."""
    calls = []
    list_page = {"total": 2, "jobPostings": [
        {"title": "Senior Software Engineer", "externalPath": "/job/us/a",
         "locationsText": "USA - Atlanta - Georgia"},
        {"title": "Senior Software Engineer", "externalPath": "/job/in/b",
         "locationsText": "India, Bengaluru"},
    ]}

    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json=list_page)
        calls.append(str(request.url))
        return httpx.Response(200, json=DETAIL)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    workday.fetch("nvidia.wd5/Site", "NVIDIA", client=client, sleep=lambda s: None)
    assert len(calls) == 1 and calls[0].endswith("/job/in/b")


def test_a_multi_location_posting_is_still_read_in_full():
    """Workday collapses multi-site roles to '2 Locations', which can hide an
    India site behind a foreign one. Never guess those away."""
    assert workday._worth_a_detail_call("Senior Platform Engineer", "3 Locations")


# --- stored postings ---------------------------------------------------------

def test_job_path_matches_the_list_endpoints_external_path():
    url = "https://usbank.wd1.myworkdayjobs.com/en-US/US_Bank_Careers/job/Brookfield-WI/Engineer_2026-1"
    assert workday.job_path(url) == "/job/Brookfield-WI/Engineer_2026-1"
    assert workday.job_path("/job/India-Bengaluru/X_JR1") == "/job/India-Bengaluru/X_JR1"
    assert workday.job_path("https://x.wd1.myworkdayjobs.com/Site") == ""


def test_a_stored_posting_costs_no_detail_request():
    """Re-reading every description every run was most of the traffic that got
    13 of 48 boards throttled on 2026-11-30."""
    from pilot.models import Job
    calls = []

    def handler(request):
        if request.method == "POST":
            return httpx.Response(200, json=LIST_PAGE)
        calls.append(str(request.url))
        return httpx.Response(200, json=DETAIL)

    stored = Job(source="workday", source_id="JR1", company="NVIDIA",
                 title="Senior Platform Software Engineer", location="India, Bengaluru",
                 url="https://nvidia.wd5.myworkdayjobs.com/en-US/Site/job/India-Bengaluru/"
                     "Senior-Platform-Software-Engineer_JR1",
                 posted_at="2026-11-13", jd_text="Kafka at scale.")
    jobs = workday.fetch("nvidia.wd5/Site", "NVIDIA",
                         client=httpx.Client(transport=httpx.MockTransport(handler)),
                         known={workday.job_path(stored.url): stored})
    assert calls == []
    assert jobs == [stored]
