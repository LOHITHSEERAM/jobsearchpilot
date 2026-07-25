from datetime import date

from pilot import filter as f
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
                  "Senior Solutions Engineer", "Senior Technical Writer"]:
        assert not f.function_ok(title), title


def test_function_accepts_backend_and_platform_roles():
    for title in ["Senior Backend Engineer", "Staff Platform Engineer",
                  "Senior Infrastructure Engineer", "Senior Software Engineer",
                  "Senior Full Stack Engineer", "Staff Engineer, Distributed Systems"]:
        assert f.function_ok(title), title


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
