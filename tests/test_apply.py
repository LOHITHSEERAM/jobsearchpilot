"""Who gets an application, and the guarantees around submitting one."""
import pytest

from pilot import apply, applicant, db, decisions, resolve
from pilot.ats import ashby, common, greenhouse, lever

from tests.test_forms import FACTS

POLICY = {"mode": "auto", "min_score": 80, "daily_cap": 10, "per_company_days": 30,
          "write_free_text": True, "tick_required_consents": True, "submit": False}
FACTS_P = {**FACTS, "policy": POLICY}


@pytest.fixture
def conn():
    connection = db.connect(":memory:")
    apply.ensure_schema(connection)
    return connection


def add(conn, company, title, location="Bengaluru, India", score=90, source="greenhouse",
        jd="Build platform services.", source_id=None, fetched=None, verdict=None):
    fetched = fetched or db.now()
    cursor = conn.execute(
        "INSERT INTO jobs (source, source_id, company, title, location, url, posted_at, jd_text,"
        " content_hash, fetched_at, first_seen_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (source, source_id or f"{company}-{title}", company, title, location,
         f"https://job-boards.greenhouse.io/{company.lower()}/jobs/123", db.today().isoformat(), jd,
         "h", fetched, fetched))
    job_id = cursor.lastrowid
    conn.execute("INSERT INTO scores VALUES (?,?,?,?,?,?,?)", (job_id, score, "v", "[]", "[]", "m", db.now()))
    if verdict:
        conn.execute("INSERT INTO knockouts VALUES (?,?,?,?,?,?)", (job_id, verdict, "[]", "[]", 0, db.now()))
    conn.commit()
    return job_id


def ids(jobs):
    return [j["id"] for j in jobs]


def test_takes_a_good_bangalore_job(conn):
    job = add(conn, "Acme", "Senior Software Engineer")
    assert ids(apply.eligible(conn, FACTS_P)[0]) == [job]


def test_skips_below_threshold_ineligible_and_other_cities(conn):
    add(conn, "Low", "Senior Software Engineer", score=70)
    add(conn, "Gate", "Senior Software Engineer", verdict="hard_no")
    add(conn, "Pune", "Senior Software Engineer", location="Pune, India")
    take, skipped = apply.eligible(conn, FACTS_P)
    assert take == []
    reasons = " | ".join(r for _, r in skipped)
    assert "ineligible" in reasons and "outside your cities" in reasons


def test_remote_india_and_india_with_bangalore_in_the_description_count(conn):
    remote = add(conn, "Remote Co", "Senior Software Engineer", location="Remote - India")
    generic = add(conn, "Generic Co", "Senior Software Engineer", location="India",
                  jd="Remote role open to candidates in India; the team sits in Bengaluru.")
    nowhere = add(conn, "Vague Co", "Senior Software Engineer", location="India", jd="Great team.")
    assert set(ids(apply.eligible(conn, FACTS_P)[0])) == {remote, generic}


def test_one_role_per_company_per_batch_highest_score_wins(conn):
    best = add(conn, "Zscaler", "Staff Engineer", score=90)
    add(conn, "Zscaler", "Senior Engineer", score=84)
    take, skipped = apply.eligible(conn, FACTS_P)
    assert ids(take) == [best]
    assert any("one per company" in r for _, r in skipped)


def test_never_twice_once_submit_was_clicked(conn):
    job = add(conn, "Acme", "Senior Software Engineer")
    conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                 " created_at, updated_at) VALUES (?, 'live', 'unknown', '{}', '[]', 1, ?, ?)",
                 (job, db.now(), db.now()))
    conn.commit()
    take, skipped = apply.eligible(conn, FACTS_P)
    assert take == [] and "already submitted" in skipped[0][1]


def test_company_applied_to_recently_is_skipped(conn):
    old = add(conn, "Acme", "Backend Engineer")
    decisions.set_status(conn, old, "applied")
    add(conn, "Acme Inc.", "Senior Software Engineer")
    take, _ = apply.eligible(conn, FACTS_P)
    assert take == []


def test_current_employer_and_dismissed_jobs_are_skipped(conn):
    add(conn, "Acme Bank", "Senior Software Engineer")
    skipped_job = add(conn, "Other", "Senior Software Engineer")
    decisions.set_status(conn, skipped_job, "skipped")
    assert apply.eligible(conn, FACTS_P)[0] == []


def test_a_posting_not_seen_on_its_board_recently_is_skipped(conn):
    add(conn, "Closed", "Senior Software Engineer", fetched="2026-01-01T00:00:00+05:30")
    take, skipped = apply.eligible(conn, FACTS_P)
    assert take == [] and "not seen on the board" in skipped[0][1]


def test_posting_age_alone_does_not_skip(conn):
    job = add(conn, "Old But Open", "Senior Software Engineer")
    conn.execute("UPDATE jobs SET posted_at = '2026-05-01' WHERE id = ?", (job,))
    conn.commit()
    assert ids(apply.eligible(conn, FACTS_P)[0]) == [job]


def test_approved_mode_only_takes_approved_jobs(conn):
    a = add(conn, "A", "Senior Software Engineer")
    add(conn, "B", "Senior Software Engineer")
    decisions.set_status(conn, a, "approved")
    facts = {**FACTS_P, "policy": {**POLICY, "mode": "approved"}}
    assert ids(apply.eligible(conn, facts)[0]) == [a]


def test_linkedin_listing_is_applied_through_the_resolved_ats_posting(conn):
    listing = add(conn, "Okta", "Senior Software Engineer - Java Developer", source="linkedin",
                  score=82, source_id="li-1")
    target = add(conn, "Okta", "Senior Software Engineer - Java Developer", score=0, source_id="gh-1")
    take, _ = apply.eligible(conn, FACTS_P, resolver=resolve.linkedin_to_ats)
    assert ids(take) == [target]
    assert take[0]["listing_id"] == listing and take[0]["discovered_via"] == "linkedin"


def test_unresolved_linkedin_listing_is_reported_not_dropped(conn):
    add(conn, "Nowhere", "Senior Engineer", source="linkedin", source_id="li-2")
    take, skipped = apply.eligible(conn, FACTS_P, resolver=resolve.linkedin_to_ats)
    assert take == [] and "LinkedIn" in skipped[0][1]


def test_his_linkedin_list_gets_the_city_and_per_company_checks_too(conn):
    # 2026-11-28: an Amazon role in Hyderabad was listed "apply yourself" although
    # he only wants Bangalore: the LinkedIn reason was decided before the city check.
    add(conn, "Amazon", "Sr. Software Dev Engineer", source="linkedin", source_id="li-3",
        location="Hyderabad, Telangana, India")
    add(conn, "Databricks", "Senior Software Engineer", source="linkedin", source_id="li-4")
    done = add(conn, "Databricks", "Sr. Software Engineer - AI", source_id="gh-9", score=70)
    decisions.set_status(conn, done, "applied")
    _, skipped = apply.eligible(conn, FACTS_P, resolver=resolve.linkedin_to_ats)
    why = {job["company"]: reason for job, reason in skipped}
    assert why["Amazon"].startswith("outside your cities")
    assert why["Databricks"].startswith("applied to Databricks")


def test_live_mode_is_refused_unless_switched_on_in_applicant_yaml(conn, tmp_path, monkeypatch):
    path = tmp_path / "applicant.yaml"
    path.write_text("identity: {first_name: A, last_name: B, email: a@b.co, phone: '+91 9000000000'}\n")
    monkeypatch.setattr(applicant, "PATH", path)
    with pytest.raises(SystemExit, match="policy.submit"):
        apply.run(conn, mode="live")


def test_company_key_ignores_legal_suffixes():
    assert apply.company_key("Okta, Inc.") == apply.company_key("okta")
    assert apply.company_key("Walmart Global Tech India") == apply.company_key("Walmart Tech")


# --- adapters: the pure parts --------------------------------------------------

def test_greenhouse_token_from_url_or_companies_yaml():
    assert greenhouse.board_token({"url": "https://job-boards.greenhouse.io/zscaler/jobs/5267221007"}, []) \
        == "zscaler"
    job = {"url": "https://databricks.com/careers/job?gh_jid=8924868002", "company": "Databricks"}
    assert greenhouse.board_token(job, [{"ats": "greenhouse", "name": "Databricks", "token": "databricks"}]) \
        == "databricks"
    adapter = greenhouse.Greenhouse.for_job({**job, "source_id": "8924868002"},
                                            [{"ats": "greenhouse", "name": "Databricks", "token": "databricks"}])
    assert adapter.apply_url() == \
        "https://job-boards.greenhouse.io/embed/job_app?for=databricks&token=8924868002"


def test_greenhouse_schema_skips_text_alternatives_and_tags_eeoc():
    schema = {"questions": [{"label": "Resume/CV", "required": True, "fields": [
        {"name": "resume", "type": "input_file", "values": []},
        {"name": "resume_text", "type": "textarea", "values": []}]}],
        "compliance": [{"type": "eeoc", "questions": [{"label": "VeteranStatus", "required": False,
                        "fields": [{"name": "veteran_status", "type": "multi_value_single_select",
                                    "values": [{"label": "I am not a protected veteran", "value": 1}]}]}]}],
        "location_questions": [{"label": "Location", "required": True, "fields": [{"name": "location"}]}]}
    fields = {f["key"]: f for f in greenhouse.fields_from_schema(schema)}
    assert "resume_text" not in fields and fields["resume"]["hint"] == "resume"
    assert fields["veteran_status"]["hint"] == "veteran"
    assert fields["candidate-location"]["kind"] == "location"


def test_lever_and_ashby_apply_urls():
    lev = lever.Lever.for_job({"url": "https://jobs.lever.co/fampay/9b8d4eaa-cd29-4aec-8dcc-a33fd78d5657"}, [])
    assert lev.apply_url() == "https://jobs.lever.co/fampay/9b8d4eaa-cd29-4aec-8dcc-a33fd78d5657/apply"
    ash = ashby.Ashby.for_job({"url": "https://jobs.ashbyhq.com/sarvam/d71ec2a3-3de6-4380-95f6-41cfc2bbdbf2"}, [])
    assert ash.apply_url().endswith("/sarvam/d71ec2a3-3de6-4380-95f6-41cfc2bbdbf2/application")


@pytest.mark.parametrize("url,text,captcha,expected", [
    ("https://x/confirmation", "", False, "confirmed"),
    ("https://jobs.lever.co/a/b/thanks", "", False, "confirmed"),
    ("https://x", "Thank you for applying to Zscaler!", False, "confirmed"),
    ("https://x", "Your application was successfully submitted.", False, "confirmed"),
    # Ashby, Aspora, 2026-12-01: read as "unknown" and stopped the batch.
    ("https://x", "Success\nThank you for wanting to join Aspora! Your application has been "
                  "accepted, and we'll get back to you soon.", False, "confirmed"),
    ("https://x", "We sent an 8-character security code to your email", False, "code_required"),
    ("https://x", "", True, "captcha"),
    ("https://x", "This field is required", False, "invalid"),
    ("https://x", "Apply for this job", False, "unknown"),
])
def test_outcome_is_read_from_the_page(url, text, captcha, expected):
    assert common.classify_outcome(url, text, captcha) == expected


def test_phone_widgets_reformatting_still_matches():
    assert common.phone_same("9000000001", "090000 00001")
    assert common.phone_same("+91 9000000001", "+919000000001")
    assert not common.phone_same("9000000001", "9000000002")


def test_a_held_greenhouse_attempt_does_not_use_up_the_company(conn):
    job = add(conn, "Zscaler", "Staff Engineer")
    conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                 " created_at, updated_at) VALUES (?, 'live', 'code_required', '{}', '[]', 1, ?, ?)",
                 (job, db.now(), db.now()))
    conn.commit()
    assert ids(apply.eligible(conn, FACTS_P)[0]) == [job]


def test_a_posting_found_closed_is_not_tried_again(conn):
    job = add(conn, "G-P", "Senior Software Engineer")
    conn.execute("INSERT INTO applications (job_id, mode, status, plan, problems, clicked_submit,"
                 " created_at, updated_at) VALUES (?, 'dry', 'closed', '{}', '[]', 0, ?, ?)",
                 (job, db.now(), db.now()))
    take, skipped = apply.eligible(conn, FACTS_P)
    assert take == [] and "closed" in skipped[0][1]


def test_a_5_to_7_year_senior_role_beats_a_staff_role_at_the_same_company(conn):
    senior = add(conn, "Zscaler", "Senior Engineer", score=82, jd="6+ years of backend experience.")
    add(conn, "Zscaler", "Staff Engineer", score=86)
    assert ids(apply.eligible(conn, FACTS_P)[0]) == [senior]


def test_level_nudge_moves_the_bar_both_ways(conn):
    near = add(conn, "Near", "Senior Software Engineer", score=76, jd="5+ years required.")
    add(conn, "Reach", "Staff Software Engineer", score=82)
    add(conn, "Eight", "Senior Software Engineer", score=84, jd="8+ years required.")
    assert ids(apply.eligible(conn, FACTS_P)[0]) == [near]
