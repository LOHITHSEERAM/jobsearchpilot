from datetime import date

from pilot import applicant, filter as f
from pilot.models import Job

TODAY = date(2026, 7, 25)


def job(**kw):
    base = dict(
        source="greenhouse",
        source_id="1",
        company="Razorpay",
        title="Senior Backend Engineer",
        url="https://example.com/1",
        location="Bengaluru",
        posted_at="2026-07-20",
        jd_text="Kafka",
    )
    base.update(kw)
    return Job(**base)


def test_normalize_title_strips_req_ids_and_punctuation():
    assert f.normalize_title("Senior Backend Engineer (REQ-1234)") == "senior backend engineer"
    assert f.normalize_title("Senior  Backend   Engineer!") == "senior backend engineer"
    assert f.normalize_title("SDE - 2, Payments") == "sde 2 payments"


def test_normalize_company_ignores_suffixes():
    assert f.normalize_company("Razorpay Software Private Limited") == "razorpay software"
    assert f.normalize_company("Postman, Inc.") == "postman"


def test_location_accepts_target_cities_and_spellings():
    for value in ["Bengaluru", "Bangalore", "BLR", "Hyderabad", "Secunderabad",
                  "Bengaluru, India", "Hyderabad / Bangalore"]:
        assert f.location_ok(value), value


def test_location_accepts_india_remote_only():
    assert f.location_ok("Remote - India")
    assert not f.location_ok("Remote")
    assert not f.location_ok("Remote - US")


def test_location_rejects_other_cities_and_missing():
    for value in ["Pune", "Gurugram", "Mumbai", "Chennai", "Singapore", "Malaysia", None, ""]:
        assert not f.location_ok(value), value


def as_candidate(monkeypatch, **facts):
    monkeypatch.setattr(applicant, "settings", lambda: facts)


def test_the_cities_are_the_candidates_from_applicant_yaml(monkeypatch):
    """Not a list in the code: someone in Pune gets Pune, under every name."""
    as_candidate(monkeypatch, location={"accepted_cities": ["Pune", "Gurgaon"]})
    for value in ["Pune, Maharashtra", "Gurugram", "Gurgaon, Haryana", "Remote - India"]:
        assert f.location_ok(value), value
    for value in ["Bengaluru", "Hyderabad"]:
        assert not f.location_ok(value), value


def test_without_accepted_cities_only_remote_roles_pass(monkeypatch):
    as_candidate(monkeypatch)
    assert not f.location_ok("Bengaluru")
    assert f.location_ok("Remote - India")


def test_years_rules_follow_the_candidates_years(monkeypatch):
    """Four years on file: the over-spec cap is five, asks of three to four are
    the sweet spot, and a title asking 1+ years is not junior for them."""
    as_candidate(monkeypatch, work={"total_years": 4})
    assert f.max_years() == 5
    assert f.experience_ok("Backend Engineer", "5+ years")
    assert not f.experience_ok("Backend Engineer", "6+ years")
    assert f.level_nudge("Backend Engineer", "3+ years") == 5
    assert f.level_nudge("Backend Engineer", "5+ years") == -5
    assert f.seniority_ok("Backend Engineer (1+ years)")


def test_without_years_on_file_no_years_rule_applies(monkeypatch):
    as_candidate(monkeypatch)
    assert f.max_years() is None
    assert f.experience_ok("Staff Engineer", "15+ years")
    assert f.level_nudge("Senior Engineer", "9+ years") == 0


def test_seniority_accepts_target_levels():
    for title in ["Senior Software Engineer", "Sr. Backend Engineer", "Staff Engineer",
                  "Principal Engineer", "Lead Backend Engineer", "SDE-2", "SDE 3",
                  "Software Engineer II", "SWE III", "Member of Technical Staff"]:
        assert f.seniority_ok(title), title


def test_seniority_rejects_wrong_levels():
    for title in ["Software Engineer Intern", "Junior Developer", "Associate Engineer",
                  "Fresher Trainee", "Engineering Manager", "Director of Engineering",
                  "SDE-1", "Software Engineer I", "Solutions Architect", "VP Engineering"]:
        assert not f.seniority_ok(title), title


def test_seniority_rejects_level_one_under_any_engineer_title():
    for title in ["Software Dev Engineer I, Amazon University", "Software Development Engineer I",
                  "Platform Engineer 1", "SDE I"]:
        assert not f.seniority_ok(title), title
    for title in ["Software Development Engineer II", "Platform Engineer 2",
                  "Software Engineer III", "Software Engineer In Test 3"]:
        assert f.seniority_ok(title), title


def test_seniority_does_not_confuse_swe_i_with_swe_ii():
    assert f.seniority_ok("SWE II")
    assert not f.seniority_ok("SWE I")


def test_seniority_accepts_roman_and_arabic_level_suffixes():
    for title in ["SDE II - AI", "SDE III - Backend Commerce",
                  "Site Reliability Engineer - 2", "Site Reliability Engineer 3",
                  "Software Development Engineer III - Backend"]:
        assert f.seniority_ok(title), title


def test_seniority_accepts_unlevelled_engineering_titles():
    for title in ["Software Engineer", "AI Agent Engineer",
                  "Forward Deployed Engineer", "Backend Engineer"]:
        assert f.seniority_ok(title), title


def test_seniority_rejects_titles_advertising_junior_year_ranges():
    assert not f.seniority_ok("Business Intelligence Engineer (2-4 years)")
    assert not f.seniority_ok("Ops Engineer 2 to 5 Years")
    assert f.seniority_ok("Site Reliability Engineer - Big Data (7 to 11 years)")
    assert f.seniority_ok("Backend Engineer (5+ years)")


def test_years_lower_bound_reads_the_first_number():
    assert f.years_lower_bound("Engineer (7 to 11 years)") == 7
    assert f.years_lower_bound("Engineer 2 to 5 Years") == 2
    assert f.years_lower_bound("Engineer (5+ years)") == 5
    assert f.years_lower_bound("Senior Backend Engineer") is None


def test_function_requires_an_engineering_title():
    for title in ["Legal Counsel", "Enterprise Account Executive",
                  "Content Creator - Trader Channel", "Supply Chain Executive",
                  "People and Culture Head", "Product Analyst II",
                  "Design Builder"]:
        assert not f.function_ok(title), title


def test_function_rejects_non_backend_roles():
    for title in ["Senior Frontend Engineer", "Senior React Developer", "Senior Android Engineer",
                  "Senior iOS Engineer", "Senior QA Engineer", "Senior SDET",
                  "Senior Data Analyst", "Senior Support Engineer",
                  "Technical Support Engineering - Azure Monitoring",
                  "Senior Solutions Engineer", "Senior Technical Writer"]:
        assert not f.function_ok(title), title


def test_function_accepts_backend_and_platform_roles():
    for title in ["Senior Backend Engineer", "Staff Platform Engineer", "Senior Software Engineer",
                  "Senior Full Stack Engineer", "Staff Engineer, Distributed Systems",
                  "Senior Software Engineer - Backend Infrastructure",
                  "Senior Software Engineer — Infra Agent Systems Remote India",
                  "Senior Platform Engineer (AI Focused)", "Staff Engineer - Systems Engineering"]:
        assert f.function_ok(title), title


def test_function_rejects_devops_type_roles():
    # 2026-11-27: "not interested in devops roles. platform engineer or backend."
    for title in ["Senior DevOps Engineer", "DevSecOps Engineer", "Staff Site Reliability Engineer",
                  "Site Reliability Engineer- II", "Senior SRE", "Cloud Engineer", "MLOps Engineer",
                  "Release Engineer", "Build and Release Engineer", "SDE 2 Infra",
                  "Senior Infrastructure Engineer", "Founding Engineer - Deployment and Infrastructure"]:
        assert not f.function_ok(title), title


def test_company_blocklist_catches_service_firms():
    for name in ["TCS", "Tata Consultancy Services", "Infosys", "Wipro Limited",
                 "Cognizant", "Accenture", "Capgemini", "HCLTech", "Tech Mahindra",
                 "LTIMindtree", "YASH Technologies", "CGI", "Virtusa", "Persistent Systems"]:
        assert not f.company_ok(name), name


def test_company_blocklist_catches_staffing_firms_seen_in_real_data():
    for name in ["Wissen Technology", "NeoSOFT Technologies", "Mobile Programming",
                 "Kickdrum", "Resultant", "GSPANN", "Brillio", "Xebia", "EPAM Systems"]:
        assert not f.company_ok(name), name


def test_company_allows_product_companies():
    for name in ["Razorpay", "PhonePe", "Postman", "Zerodha", "Freshworks", "Meesho",
                 "Zluri", "Hiver", "yellow.ai", "Tide", "Toast", "Rakuten",
                 "Capital One", "IDFC First Bank", "Jio Platforms Limited"]:
        assert f.company_ok(name), name


def test_freshness_window():
    assert f.is_fresh("2026-07-25", TODAY)
    assert f.is_fresh("2026-07-05", TODAY)
    assert not f.is_fresh("2026-07-03", TODAY)
    assert not f.is_fresh("2025-09-24", TODAY)


def test_missing_posted_date_is_kept():
    assert f.is_fresh(None, TODAY)


def test_apply_rules_dedupes_same_company_and_title():
    jobs = [
        job(source_id="1", posted_at="2026-07-10"),
        job(source_id="2", title="Senior Backend Engineer (REQ-99)", posted_at="2026-07-20"),
    ]
    survivors, _ = f.apply_rules(jobs, TODAY)
    assert len(survivors) == 1
    assert survivors[0].posted_at == "2026-07-20"


def test_a_passing_copy_beats_a_newer_one_that_fails():
    # InMobi, 2026-12-01: the Lucknow copy was newer and hid the Bangalore one for good.
    jobs = [
        job(source_id="1", source="instahyre", location="Bangalore", posted_at="2026-07-18"),
        job(source_id="2", location="Lucknow", posted_at="2026-07-22"),
    ]
    survivors, rejections = f.apply_rules(jobs, TODAY)
    assert [j.source_id for j in survivors] == ["1"]
    assert rejections == []


def test_same_title_roles_on_one_board_with_different_descriptions_are_all_kept():
    # Microsoft had six "Senior Software Engineer" teams in Bangalore on 2026-12-01.
    jobs = [
        job(source_id="1", jd_text="Azure storage, Kafka", posted_at="2026-07-10"),
        job(source_id="2", jd_text="Teams calling, Kafka", posted_at="2026-07-12"),
        job(source_id="3", jd_text="Teams calling, Kafka", posted_at="2026-07-11"),  # per-city copy
        job(source_id="9", source="linkedin", jd_text="repost", posted_at="2026-07-21"),
    ]
    survivors, _ = f.apply_rules(jobs, TODAY)
    assert sorted(j.source_id for j in survivors) == ["1", "2"]


def test_a_repost_on_another_board_still_counts_once():
    jobs = [job(source_id="1", posted_at="2026-07-10"),
            job(source_id="9", source="linkedin", jd_text="repost", posted_at="2026-07-21")]
    survivors, _ = f.apply_rules(jobs, TODAY)
    assert [j.source_id for j in survivors] == ["9"]


def test_apply_rules_reports_rejection_reasons():
    jobs = [
        job(source_id="1", company="Alpha", location="Pune"),
        job(source_id="2", company="Beta", title="Junior Developer"),
        job(source_id="3", company="Infosys"),
        job(source_id="4", company="Delta", posted_at="2026-01-01"),
        job(source_id="5", company="Epsilon", title="Senior Frontend Engineer"),
        job(source_id="6", company="Zeta"),
    ]
    survivors, rejections = f.apply_rules(jobs, TODAY)
    assert len(survivors) == 1
    reasons = {j.source_id: reason for j, reason in rejections}
    assert reasons["1"] == "location"
    assert reasons["2"] == "seniority"
    assert reasons["3"] == "company"
    assert reasons["4"] == "stale"
    assert reasons["5"] == "function"


# --- over-spec postings ----------------------------------------------------
# He has 7 years. Every string below is from a real posting in pilot.db on
# 2026-11-23, where the first version of this rule (title-only, no upper bound)
# let 10-year roles through.

import pytest

from pilot import filter as over


@pytest.mark.parametrize("jd,years", [
    ("7–10 years of software engineering experience building platforms", 7),
    ("8-12 years building production backend systems, with depth in Go", 8),
    ("6 to 10 years of software engineering, with some of it at scale", 6),
    ("8-10 Yrs", 8),
    ("10+ years of experience developing large-scale distributed systems", 10),
    ("Minimum 5 years of experience", 5),
])
def test_reads_the_lower_bound_of_a_range_not_the_top(jd, years):
    """A posting asking for '7-10 years' wants a minimum of seven, and he has
    seven. Reading the top of the range instead would have thrown away four of
    the five highest-scoring matches in the database."""
    assert over.required_years(jd) == years


def test_company_history_is_not_an_experience_requirement():
    """Morgan Stanley: 'we've done that for 90 years'."""
    assert over.required_years("we have done that for 90 years") is None


def test_the_largest_minimum_in_the_posting_is_the_binding_one():
    jd = "3+ years with Kubernetes. 10+ years of overall engineering experience."
    assert over.required_years(jd) == 10


def test_silence_is_not_a_wall():
    """Most postings never state a number; they must not be filtered out."""
    assert over.required_years("Senior Backend Engineer, Bengaluru") is None
    assert over.experience_ok("Senior Backend Engineer", "Build things.")


@pytest.mark.parametrize("jd,keep", [
    ("7-10 years of software engineering experience", True),
    ("8-12 years building production backend systems", True),
    ("9+ years of experience required", False),
    ("10+ years of experience developing large-scale systems", False),
])
def test_default_cap_keeps_eight_and_drops_nine(jd, keep):
    assert over.experience_ok("Senior Software Engineer", jd) is keep


def test_cap_is_configurable(monkeypatch):
    jd = "8-12 years building production backend systems"
    monkeypatch.setenv("PILOT_MAX_YEARS", "7")
    assert not over.experience_ok("Staff Engineer", jd)
    monkeypatch.setenv("PILOT_MAX_YEARS", "8")
    assert over.experience_ok("Staff Engineer", jd)


def test_a_broken_env_value_falls_back_to_one_year_past_the_candidates(monkeypatch):
    monkeypatch.setenv("PILOT_MAX_YEARS", "lots")
    assert over.max_years() == 8          # tests/fixtures/applicant.yaml: 7 years


def test_over_spec_rule_runs_in_the_funnel():
    assert any(name == "over-spec" for name, _ in over.RULES)


@pytest.mark.parametrize("title,jd,nudge", [
    ("Senior Software Engineer", "5+ years of backend experience", 5),
    ("SDE III", "6-9 years building distributed systems; 2+ years Kafka", 5),
    ("Senior Backend Engineer", "7 years of experience", 5),
    ("Senior Backend Engineer", "8+ years of experience", -5),
    ("Staff Software Engineer", "6+ years", -5),
    ("Principal Engineer", "", -5),
    ("Lead Engineer - Payments", "", -5),
    ("Senior Software Engineer", "3+ years", 0),
    ("Senior Software Engineer", "Build the ledger.", 0),
])
def test_level_nudge_prefers_5_to_7_year_senior_roles_over_staff_and_8_plus(title, jd, nudge):
    assert f.level_nudge(title, jd) == nudge


def test_consulting_and_services_firms_named_on_2026_11_27_are_out():
    # Sai, 2026-11-27: "dont apply to service based or consulting companies".
    for name in ["Deloitte", "KPMG", "Genpact", "Altimetrik", "Sigmoid", "Tiger Analytics",
                 "Publicis Sapient", "Globant", "NTT DATA", "Synechron", "Fractal"]:
        assert not f.company_ok(name), name


def test_a_services_name_gives_an_unlisted_firm_away():
    for name in ["SRS Consulting Inc", "ThoughtSol Infotech Ltd.", "Infojini Consulting",
                 "Aspyra Hr Services", "Quess IT Solutions", "Infinityquest It Services"]:
        assert not f.company_ok(name), name


def test_a_portal_posting_that_describes_a_services_employer_is_out():
    assert not f.company_ok("Neoqubit", "About the company: Neoqubit is a technology consulting firm.")
    assert not f.company_ok("ITTI", "About the company: ITTI provides software services to banks.")
    assert not f.company_ok("Accellor", "About the company: cloud, application, and product "
                                        "engineering services")
    assert not f.company_ok("Acme", "Industry: Recruitment / Staffing")
    assert not f.company_ok("Acme", "Posted by: a recruitment consultant, for a client")
    assert not f.company_ok("G-P", "We are hiring on behalf of our client, a fintech.")


def test_product_companies_with_a_services_arm_or_a_noisy_tag_stay_in():
    assert f.company_ok("Impact Analytics", "About the company: Impact Analytics is an AI-native "
                                            "SaaS and consulting company with an integrated platform.")
    # Naukri tags GitLab and Allstate "IT Services & Consulting": that tag alone decides nothing.
    assert f.company_ok("Gitlab", "Industry: IT Services & Consulting")
    assert f.company_ok("Allstate", "Industry: IT Services & Consulting")
    assert f.company_ok("Cognite", "Company tagline: A global industrial software-as-a-service leader")


# --- pay below his current CTC ---------------------------------------------
# Sai, 2026-11-28: "skip jobs below my current ctc" (43 LPA in applicant.yaml).
# The strings are from real postings in pilot.db.

def test_a_stated_pay_range_is_read_in_lakhs():
    assert f.stated_pay_lpa("Experience required: 4-9 years\nSalary: 25-40 Lacs\n") == 40
    assert f.stated_pay_lpa("COMPENSATION RANGE: 3-4.5 LPA (FRESHERS)") == 4.5
    assert f.stated_pay_lpa("The annual Fixed salary for this position is between "
                            "25 LPA - 30 LPA (Fixed)") == 30
    assert f.stated_pay_lpa("Compensation Range: ₹6–10 LPA, based on experience") == 10
    assert f.stated_pay_lpa("Compensation. Salary in the 40L-75L range plus meals") == 75
    assert f.stated_pay_lpa("CTC: up to 50 LPA") == 50


def test_a_full_rupee_range_is_read_even_on_the_line_below_its_label():
    assert f.stated_pay_lpa("Annual base salary range (excluding equity and bonus):\n\n"
                            "₹3,419,600—₹3,419,600 INR\n\nApplication Limit: 3") == 34.196
    assert f.stated_pay_lpa("Base Salary Range:\n\nBase Pay Range\n\n"
                            "₹3,323,700—₹4,062,300 INR") == 40.623
    assert f.stated_pay_lpa("CTC: INR 45,00,000 - 60,00,000 per annum") == 60


def test_figures_that_are_not_a_pay_ceiling_are_ignored():
    for text in [
        "Salary: Not Disclosed",
        "with loan offerings ranging from ₹50,000 to ₹5 Lakh, we're enabling flexible "
        "pay-later credit lines",                                        # CRED: a loan
        "hitting quota (typically in the ₹2–5 Cr / $300K–$750K range)",  # Kong: sales quota
        "we have set the midpoint of the salary band for this role at 3,398,800 INR",
        "Salary: ₹25,000/month + Incentives",
        "Fixed Salary: ₹2,50,000 - ₹3,00,000 per month",
        "Salary: $113,672 - $144,750/yr",
        "Experience required: 5-7 years",
        "Salary: Not Disclosed\nEmployment: Full Time\nKey skills: Java\n\n"
        "We serve 5-10 lakh merchants",                                  # three lines on
        "We offer a great package. Our app has 5-10 lakh users.",       # another sentence
    ]:
        assert f.stated_pay_lpa(text) is None, text


def test_pay_below_the_floor_is_skipped_and_at_or_above_it_kept():
    assert not f.pay_ok("Salary: 25-40 Lacs", floor=43)
    assert f.pay_ok("Salary: 33-43 Lacs", floor=43)       # not below
    assert f.pay_ok("Salary: 40-55 Lacs", floor=43)
    assert f.pay_ok("Salary: Not Disclosed", floor=43)
    assert f.pay_ok("Salary: 25-40 Lacs", floor=0)        # no CTC on file: no rule


def test_apply_rules_names_pay_as_the_reason(monkeypatch):
    monkeypatch.setattr(f, "pay_floor", lambda: 43)
    jobs = [job(source_id="1", company="Krazy Bee", jd_text="Salary: 25-40 Lacs\nKafka"),
            job(source_id="2", company="Tarlan Ai", jd_text="Salary: 40-55 Lacs\nKafka")]
    survivors, rejections = f.apply_rules(jobs, TODAY)
    assert [j.company for j in survivors] == ["Tarlan Ai"]
    assert [(j.company, reason) for j, reason in rejections] == [("Krazy Bee", "pay")]
