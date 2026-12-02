"""Naukri's own JSON (as its pages fetch it) to jobs. Shapes trimmed from real
responses captured 2026-11-27 in the logged-in TopTier UI."""
from pilot.sources import naukri

SEARCH = {
    "noOfJobs": 2824, "isLoggedIn": True,
    "jobDetails": [
        {"title": "Senior Java Developer", "jobId": "090726031275", "companyName": "Epam Systems",
         "placeholders": [{"type": "experience", "label": "6-11 Yrs"},
                          {"type": "salary", "label": "Not disclosed"},
                          {"type": "location", "label": "Hyderabad, Pune, Bengaluru"}],
         "jdURL": "/job-listings-senior-java-developer-epam-systems-090726031275",
         "tagsAndSkills": "Java, Spring Boot, Microservices",
         "jobDescription": "Strong Java fundamentals,<br>hands-on backend work",
         "createdDate": 1793775452002, "jobApplyType": "quickApply", "companyApplyJob": False,
         "questionnaireIdPresent": True},
        {"title": "Staff Engineer", "jobId": "111", "companyName": "Elsewhere",
         "placeholders": [{"type": "location", "label": "Bengaluru"}],
         "jdURL": "/job-listings-staff-engineer-111", "createdDate": 1793775452002,
         "jobApplyType": "companyApply", "companyApplyJob": True},
        {"title": "", "jobId": "222", "companyName": "No Title"},
    ],
}
RECOMMENDED = {"recommendedClusters": {"noOfJobs": 367, "jobDetails": [
    {"title": "Software Engineer", "jobId": "251126016769", "companyName": "Expressrcm",
     "placeholders": [{"type": "location", "label": "Bengaluru"}],
     "jdURL": "/job-listings-software-engineer-expressrcm-251126016769",
     "createdDate": 1795590972509, "jobApplyType": "quickApply", "isApplied": True}]}}
DETAIL = {"loggedIn": True, "jobDetails": {
    "title": "Software Engineer", "jobId": "251126016769",
    "description": "<p><b>Roles and Responsibilities :</b></p><ul><li>Design backend systems in "
                   "Python and FastAPI.</li></ul>",
    "keySkills": {"other": [{"label": "Rabbitmq"}, {"label": "Backend"}],
                  "preferred": [{"label": "Python"}]},
    "minimumExperience": 5, "maximumExperience": 10,
    "locations": [{"label": "Bengaluru", "url": "https://www.naukri.com/jobs-in-bangalore"}],
    "salaryDetail": {"label": "Not Disclosed"}, "employmentType": "Full Time, Permanent",
    "jobApplyType": "quickApply", "hideApplyButton": False, "createdDate": "2026-11-25 12:46:12"}}


def test_search_listings_map_to_absolute_urls_and_dates():
    items = naukri.parse_listings(SEARCH)
    assert [i["job_id"] for i in items] == ["090726031275", "111"]      # untitled one dropped
    first = items[0]
    assert first["url"] == "https://www.naukri.com/job-listings-senior-java-developer-epam-systems-090726031275"
    assert first["company"] == "Epam Systems"
    assert first["location"] == "Hyderabad, Pune, Bengaluru"
    assert first["experience"] == "6-11 Yrs"
    assert first["posted_at"] == "2026-11-04"     # "23 Days Ago" on 2026-11-27
    assert "Strong Java fundamentals" in first["summary"] and "<br>" not in first["summary"]


def test_only_quick_apply_listings_apply_on_naukri():
    first, company_site = naukri.parse_listings(SEARCH)
    assert first["quick_apply"] is True
    assert company_site["quick_apply"] is False


def test_recommendations_are_read_too_and_carry_the_applied_flag():
    (item,) = naukri.parse_listings(RECOMMENDED)
    assert item["job_id"] == "251126016769" and item["applied"] is True


def test_unknown_payloads_give_nothing():
    assert naukri.parse_listings({}) == []
    assert naukri.parse_listings(None) == []
    assert naukri.parse_detail({"jobDetails": {"title": "x"}}) is None
    assert naukri.parse_detail(None) is None


def test_detail_keeps_the_full_description_skills_and_years():
    detail = naukri.parse_detail(DETAIL)
    assert "Design backend systems in Python and FastAPI." in detail["description"]
    assert set(detail["skills"]) == {"Rabbitmq", "Backend", "Python"}
    assert (detail["min_years"], detail["max_years"]) == (5, 10)
    assert detail["locations"] == ["Bengaluru"]
    assert detail["quick_apply"] is True
    assert detail["posted_at"] == "2026-11-25"


def test_a_job_with_its_detail_is_marked_full_and_states_the_years():
    (item,) = naukri.parse_listings(RECOMMENDED)
    job = naukri.to_job(item, naukri.parse_detail(DETAIL))
    assert job.source == "naukri" and job.source_id == "251126016769"
    assert job.jd_text.startswith(naukri.FULL)
    assert "Experience required: 5-10 years" in job.jd_text
    assert "FastAPI" in job.jd_text
    assert job.location == "Bengaluru"
    assert job.posted_at == "2026-11-25"


def test_a_job_without_its_detail_says_it_is_only_a_summary():
    item = naukri.parse_listings(SEARCH)[0]
    job = naukri.to_job(item)
    assert job.jd_text.startswith("SOURCE: Naukri listing summary")
    assert "Experience required: 6-11 Yrs" in job.jd_text


def test_naukri_says_who_the_employer_is_in_lines_the_filter_reads():
    from pilot import filter as f
    detail = {**naukri.parse_detail(DETAIL), "industry": "Recruitment / Staffing", "consultant": True}
    (item,) = naukri.parse_listings(RECOMMENDED)
    job = naukri.to_job(item, detail)
    assert "Industry: Recruitment / Staffing" in job.jd_text
    assert "Posted by: a recruitment consultant" in job.jd_text
    assert not f.company_ok(job.company, job.jd_text)
