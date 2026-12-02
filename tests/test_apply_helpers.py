"""Resolver, inbox code reader, written-answer guard and applicant file."""
import pytest

from pilot import answers, applicant, inbox, resolve


def test_resolver_unique_title_match():
    listing = {"title": "Sr. Software Engineer- Databricks AI", "location": "Bengaluru"}
    rows = [{"id": 1, "title": "Sr. Software Engineer- Databricks AI", "location": "Bengaluru"},
            {"id": 2, "title": "Staff Software Engineer- Databricks AI", "location": "Bengaluru"}]
    assert resolve.best_match(listing, rows)["id"] == 1


def test_resolver_refuses_ambiguous_same_titles():
    listing = {"title": "Senior Software Engineer", "location": "Bangalore", "jd_text": ""}
    rows = [{"id": 1, "title": "Senior Software Engineer", "location": "Bangalore"},
            {"id": 2, "title": "Senior Software Engineer", "location": "Bangalore"}]
    assert resolve.best_match(listing, rows) is None


def test_resolver_uses_location_to_split_regional_copies():
    listing = {"title": "Senior Software Engineer — Infra Agent Systems Remote India", "location": "India"}
    rows = [{"id": 1, "title": "Senior Software Engineer — Infra Agent Systems", "location": "San Francisco"},
            {"id": 2, "title": "Senior Software Engineer — Infra Agent Systems", "location": "India"}]
    assert resolve.best_match(listing, rows)["id"] == 2


def test_resolver_keeps_words_in_parentheses():
    listing = {"title": "Senior Platform Engineer (AI Focused)", "location": "Bengaluru"}
    rows = [{"id": 1, "title": "Senior Platform Engineer", "location": "Bengaluru"},
            {"id": 2, "title": "Senior Platform Engineer (AI Focused)", "location": "Bengaluru"}]
    assert resolve.best_match(listing, rows)["id"] == 2


def test_resolver_drops_requisition_codes():
    assert resolve.similarity("Sr Engineer, AI [T500-27954]", "Senior Engineer, AI") == 1.0


@pytest.mark.parametrize("body,code", [
    ("Copy and paste this code into the security code field on your application: Ab3dE9kQ", "Ab3dE9kQ"),
    ("Your verification code is: 7HJ2KQ9P\nIt expires in 10 minutes.", "7HJ2KQ9P"),
    ("Security code\n\n  XQ7PL2MN  \n\nIf you did not apply, ignore this.", "XQ7PL2MN"),
])
def test_inbox_extracts_the_security_code(body, code):
    assert inbox.extract_code(body) == code


def test_inbox_ignores_ordinary_words():
    assert inbox.extract_code("Thanks for your application. We received everything.") is None


def test_inbox_is_off_without_credentials(monkeypatch):
    monkeypatch.delenv("PILOT_IMAP_USER", raising=False)
    monkeypatch.delenv("PILOT_IMAP_PASSWORD", raising=False)
    assert inbox.wait_for_code(since=0, timeout=1) is None


DOC = {"summary": "Backend engineer building Kafka and Kubernetes platforms with *45+* tools.",
       "skills": [{"label": "Languages", "items": ["Java", "Go"]}],
       "jobs": [{"company": "Zeta", "header": "Zeta | Senior Software Engineer | Aug 2024 - Aug 2026",
                 "bullets": [{"id": 1, "text": "Built an agent platform on Kubernetes"}], "projects": []},
                {"company": "TCS", "header": "TCS | Backend Engineer | Jul 2019 - Jul 2022",
                 "bullets": [{"id": 2, "text": "Built Java services"}], "projects": []}],
       "tail": ""}
JOB = {"company": "Databricks", "title": "Senior Software Engineer"}


def test_answer_check_accepts_grounded_prose():
    assert answers.check("I built an agent platform on Kubernetes at Zeta and want to bring that to "
                         "Databricks.", "Why Databricks?", DOC, JOB) is None


def test_answer_check_rejects_invented_technology_and_numbers():
    assert answers.check("I scaled Snowflake pipelines at Zeta.", "Why?", DOC, JOB)
    assert answers.check("I cut latency by 73% at Zeta.", "Why?", DOC, JOB)
    assert answers.check("CANNOT_ANSWER", "Why?", DOC, JOB)


def test_answer_check_bounds_years_by_the_dated_career():
    assert answers.check("3", "How many years of experience with Kubernetes?", DOC, JOB) is None
    assert answers.check("12", "How many years of experience with Kubernetes?", DOC, JOB)


def test_applicant_file_validation(tmp_path):
    path = tmp_path / "applicant.yaml"
    path.write_text("identity: {first_name: A}\n")
    with pytest.raises(applicant.ApplicantError, match="missing"):
        applicant.load(path)
    with pytest.raises(applicant.ApplicantError, match="not found"):
        applicant.load(tmp_path / "nope.yaml")


def test_applicant_derivations():
    facts = {"identity": {"first_name": "A", "last_name": "B", "phone": "+91-9000000001"},
             "compensation": {"current_lpa": 43, "expected_lpa_min": 45, "expected_lpa_max": 50},
             "work": {"notice_period_days": 30}}
    assert applicant.phone_parts(facts) == ("+91", "9000000001", "+91 9000000001")
    assert applicant.expected_ctc_text(facts) == "45-50 LPA"
    assert applicant.notice_text(facts) == "30 days"


def test_contact_details_are_copied_from_the_resume_header():
    header = ('[someone\\@example.com] + dot + [+91-9000000001],\n'
              '[Bangalore, India] + dot\n + link("https://linkedin.com/in/someone-1")[x],')
    contact = applicant.contact_from_resume(header)
    assert contact == {"email": "someone@example.com", "phone": "+91-9000000001",
                       "linkedin": "https://linkedin.com/in/someone-1", "location": "Bangalore, India"}


def test_answer_check_allows_the_questions_own_words_and_spelled_out_months():
    assert answers.check("Fam is where I would like to bring the platform work I built at Zeta.",
                         "What excites you about Fam?", DOC, {"company": "FamPay", "title": "SDE 2"}) is None
    assert answers.check("I have built Java services since July 2019 at TCS.",
                         "Tell us about your backend experience.", DOC, JOB) is None
    assert answers.check("I have built Java services since March 2019.", "Why?", DOC, JOB)


def test_saved_answers_are_validated(tmp_path):
    path = tmp_path / "applicant.yaml"
    base = "identity: {first_name: A, last_name: B, email: a@b.co, phone: '+91 9000000000'}\n"
    path.write_text(base + "answers:\n  - {question: 'jvm', answer: Java}\n")
    assert applicant.load(path)["answers"][0]["answer"] == "Java"
    path.write_text(base + "answers:\n  - {question: 'jvm('}\n")
    with pytest.raises(applicant.ApplicantError, match="answers"):
        applicant.load(path)


def test_by_hand_covers_every_site_the_pilot_cannot_submit_on():
    """The apply-yourself list on the page is built from these reasons."""
    from pilot import apply as applying
    for site in ("linkedin", "workday", "smartrecruiters", "amazon", "eightfold", "atlassian",
                 "oraclecloud"):
        assert applying.by_hand(applying.SITE_REASONS[site]), site
    assert applying.by_hand("no fillable form for somewhere")
    assert not applying.by_hand("outside your cities: Hyderabad, Telangana, India")
    assert not applying.by_hand("already applied")
