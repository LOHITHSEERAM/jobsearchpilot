"""Boards added on 2026-11-30, when he asked for more jobs: SmartRecruiters
(PhonePe, Swiggy, ServiceNow, LinkedIn...), Amazon, Microsoft (Eightfold) and
Atlassian. Fixtures mirror the live payload shapes read that day."""

import httpx

from pilot.sources import amazon, atlassian, eightfold, oraclecloud, smartrecruiters


def mock_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


# --- SmartRecruiters ----------------------------------------------------------

SR_LIST = {"totalFound": 3, "content": [
    {"id": "1", "name": "Software Engineer, Backend  (5-7 years) ", "releasedDate": "2026-11-27T10:27:40Z",
     "location": {"city": "Bengaluru", "region": "Karnataka", "country": "in"}},
    {"id": "2", "name": "Key Account Manager", "releasedDate": "2026-11-27T10:00:00Z",
     "location": {"city": "Bengaluru", "region": "Karnataka", "country": "in"}},
    {"id": "3", "name": "Senior Backend Engineer", "releasedDate": "2026-11-27T10:00:00Z",
     "location": {"city": "Pune", "region": "Maharashtra", "country": "in"}},
]}
SR_DETAIL = {"active": True, "postingUrl": "https://jobs.smartrecruiters.com/PHONEPELIMITED/1-se",
             "jobAd": {"sections": {
                 "companyDescription": {"title": "Company Description", "text": "<p>PhonePe</p>"},
                 "jobDescription": {"title": "Job Description", "text": "<p>Build <b>Kafka</b> systems</p>"},
                 "qualifications": {"title": "Qualifications", "text": "<ul><li>Java</li></ul>"}}}}


def test_smartrecruiters_reads_only_postings_the_filter_could_keep():
    details = []

    def handler(request):
        if request.url.path.endswith("/postings"):
            assert request.url.params["country"] == "in"
            return httpx.Response(200, json=SR_LIST)
        details.append(request.url.path)
        return httpx.Response(200, json=SR_DETAIL)

    jobs = smartrecruiters.fetch("PHONEPELIMITED", "PhonePe", client=mock_client(handler),
                                 sleep=lambda s: None)
    assert details == ["/v1/companies/PHONEPELIMITED/postings/1"], "a sales role or Pune cost a request"
    job = jobs[0]
    assert (job.source, job.source_id, job.company) == ("smartrecruiters", "1", "PhonePe")
    assert job.title == "Software Engineer, Backend  (5-7 years)"
    assert job.location == "Bengaluru, Karnataka, India"
    assert job.posted_at == "2026-11-27"
    assert job.url.endswith("/1-se")
    assert "Kafka" in job.jd_text and "Java" in job.jd_text and "<" not in job.jd_text


def test_smartrecruiters_drops_inactive_postings():
    def handler(request):
        if request.url.path.endswith("/postings"):
            return httpx.Response(200, json=SR_LIST)
        return httpx.Response(200, json={**SR_DETAIL, "active": False})

    assert smartrecruiters.fetch("X", "X", client=mock_client(handler), sleep=lambda s: None) == []


def test_smartrecruiters_marks_remote_postings():
    assert smartrecruiters.place({"city": "Bengaluru", "country": "in", "remote": True}) \
        == "Remote, Bengaluru, India"


# --- Amazon ---------------------------------------------------------------------

AMAZON_PAGE = {"hits": 2, "jobs": [
    {"id_icims": "10615371", "title": "SDE III, Global Trade", "posted_date": "November 26, 2026",
     "normalized_location": "Bengaluru, Karnataka, IND", "job_path": "/en/jobs/10615371/sde-iii",
     "description": "Own <b>trade</b> systems", "basic_qualifications": "- 5+ years<br/>- Java",
     "preferred_qualifications": "- AWS"},
    {"id_icims": "2", "title": "Software Dev Engineer I, University", "posted_date": "November 26, 2026",
     "normalized_location": "Bengaluru, Karnataka, IND", "job_path": "/en/jobs/2/sde-i",
     "description": "x"},
]}


def test_amazon_maps_the_search_json_and_keeps_qualifications():
    def handler(request):
        assert request.url.params["normalized_city_name[]"] == "Bengaluru"
        assert request.url.params["category[]"] == "software-development"
        return httpx.Response(200, json=AMAZON_PAGE)

    jobs = amazon.fetch("Bengaluru/software-development", "Amazon", client=mock_client(handler))
    assert [j.source_id for j in jobs] == ["10615371"], "an SDE I role was kept"
    job = jobs[0]
    assert job.url == "https://www.amazon.jobs/en/jobs/10615371/sde-iii"
    assert job.posted_at == "2026-11-26"
    assert "Basic qualifications" in job.jd_text and "Java" in job.jd_text
    assert "<b>" not in job.jd_text


def test_amazon_bad_dates_are_unknown_not_errors():
    assert amazon.iso_day("4 days") is None


# --- Eightfold (Microsoft) -----------------------------------------------------

MS_LIST = {"data": {"count": 2, "positions": [
    {"id": 11, "name": "Senior Software Engineer", "locations": ["India, Karnataka, Bangalore"],
     "postedTs": 1796026420, "positionUrl": "/careers/job/11"},
    {"id": 12, "name": "Technical Support Engineering", "locations": ["India, Karnataka, Bangalore"],
     "postedTs": 1796026420, "positionUrl": "/careers/job/12"},
]}}
MS_DETAIL = {"data": {"jobDescription": "<p>Azure <b>storage</b></p>",
                      "publicUrl": "https://apply.careers.microsoft.com/careers/job/11"}}


def test_eightfold_reads_detail_only_for_engineering_roles():
    details = []

    def handler(request):
        if request.url.path.endswith("/search"):
            assert request.url.params["domain"] == "microsoft.com"
            return httpx.Response(200, json=MS_LIST)
        details.append(request.url.params["position_id"])
        return httpx.Response(200, json=MS_DETAIL)

    jobs = eightfold.fetch("apply.careers.microsoft.com/microsoft.com", "Microsoft",
                           client=mock_client(handler), sleep=lambda s: None)
    assert details == ["11"]
    assert jobs[0].url.endswith("/careers/job/11")
    assert jobs[0].jd_text == "Azure storage"
    assert jobs[0].posted_at and jobs[0].posted_at.startswith("2026")


def test_eightfold_waits_out_a_429():
    calls, waits = [], []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, text="Please try again later")
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"data": {"count": 0, "positions": []}})
        return httpx.Response(200, json=MS_DETAIL)

    assert eightfold.fetch("h/d", "M", client=mock_client(handler), sleep=waits.append) == []
    assert waits == [eightfold.BACKOFF]


def test_eightfold_token_needs_host_and_domain():
    try:
        eightfold.parse_token("apply.careers.microsoft.com")
    except ValueError:
        return
    raise AssertionError("a token without a domain was accepted")


# --- Atlassian ---------------------------------------------------------------

ATLASSIAN = [
    {"id": "27391", "title": "Senior Backend Software Engineer",
     "locations": ["Bengaluru - India -   Bengaluru,  560071 India", "Remote - Remote"],
     "overview": "<p>Data platforms</p>", "qualifications": "<ul><li>Java</li></ul>",
     "applyUrl": "https://careers-apac-atlassian.icims.com/jobs/27391/job"},
    {"id": "2", "title": "Senior Backend Software Engineer", "locations": ["Sydney - Australia"],
     "overview": "x", "applyUrl": "u"},
    {"id": "3", "title": "Account Executive", "locations": ["Bengaluru - India"], "overview": "x"},
]


def test_atlassian_keeps_engineering_roles_in_his_cities():
    def handler(request):
        return httpx.Response(200, json=ATLASSIAN)

    jobs = atlassian.fetch("atlassian", "Atlassian", client=mock_client(handler))
    assert [j.source_id for j in jobs] == ["27391"]
    assert jobs[0].location == "Bengaluru - India; Remote - Remote"
    assert "Qualifications" in jobs[0].jd_text and "Java" in jobs[0].jd_text


# --- Oracle Recruiting Cloud (Oracle, JPMorgan) -------------------------------

ORC_LIST = {"items": [{"TotalJobsCount": 2, "requisitionList": [
    {"Id": "210804812", "Title": "Lead Software Engineer Agentic AI Solutions",
     "PrimaryLocation": "Bengaluru, Karnataka, India", "PostedDate": "2026-11-30"},
    {"Id": "2", "Title": "Senior Principal Consultant",
     "PrimaryLocation": "Bengaluru, Karnataka, India", "PostedDate": "2026-11-30"},
]}]}
ORC_DETAIL = {"items": [{"ExternalDescriptionStr": "<div>Build <b>agentic</b> systems</div>",
                         "ExternalQualificationsStr": "<ul><li>Java</li></ul>"}]}


def test_oraclecloud_filters_by_location_facet_and_reads_details_for_engineers():
    details = []

    def handler(request):
        url = str(request.url)
        if "recruitingCEJobRequisitions?" in url:
            assert "selectedLocationsFacet=300000081145775" in url
            assert "siteNumber=CX_1001" in url
            return httpx.Response(200, json=ORC_LIST)
        details.append(url)
        return httpx.Response(200, json=ORC_DETAIL)

    jobs = oraclecloud.fetch("jpmc.fa.oraclecloud.com/CX_1001/300000081145775", "JPMorgan Chase",
                             client=mock_client(handler), sleep=lambda s: None)
    assert len(details) == 1, "a consultant role cost a detail request"
    job = jobs[0]
    assert (job.source, job.source_id, job.posted_at) == ("oraclecloud", "210804812", "2026-11-30")
    assert job.url == ("https://jpmc.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/"
                       "CX_1001/job/210804812")
    assert "agentic" in job.jd_text and "Java" in job.jd_text and "<" not in job.jd_text


def test_oraclecloud_skips_a_posting_with_no_description():
    def handler(request):
        if "recruitingCEJobRequisitions?" in str(request.url):
            return httpx.Response(200, json=ORC_LIST)
        return httpx.Response(200, json={"items": [{}]})

    assert oraclecloud.fetch("h/S/1", "X", client=mock_client(handler), sleep=lambda s: None) == []


def test_oraclecloud_token_needs_three_parts():
    try:
        oraclecloud.parse_token("jpmc.fa.oraclecloud.com/CX_1001")
    except ValueError:
        return
    raise AssertionError("a token without a location id was accepted")
