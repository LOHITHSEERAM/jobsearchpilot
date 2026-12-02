"""The form planner: what gets typed into a real employer's form.

Every label below is either taken verbatim from a live Greenhouse/Lever form or
is a regression for a misreading caught while building this (each would have
put a false answer on a real application)."""
import json
from datetime import date
from pathlib import Path

import pytest

from pilot import forms
from pilot.ats import greenhouse

FIXTURES = Path(__file__).parent / "fixtures" / "forms"

FACTS = {
    "identity": {"first_name": "Testa", "last_name": "Person", "preferred_name": "Testa",
                 "email": "testa@example.com", "phone": "+91-9000000001",
                 "phone_country_code": "+91", "linkedin": "https://linkedin.com/in/testa",
                 "github": "", "website": ""},
    "address": {"line1": "Flat 1, Block A", "line2": "Some Layout", "city": "Bengaluru",
                "state": "Karnataka", "postal_code": "560001", "country": "India"},
    "work": {"current_company": "Acme Bank", "current_title": "Associate Vice President",
             "total_years": 7, "notice_period_days": 30, "employers": ["Acme Bank", "Zeta", "TCS"]},
    "education": {"degree": "Bachelor of Engineering (B.E.)", "degree_level": "Bachelor's",
                  "discipline": "Computer Science", "school": "Some Institute", "graduation_year": 2019},
    "compensation": {"currency": "INR", "current_lpa": 43, "expected_lpa_min": 45, "expected_lpa_max": 50},
    "location": {"base_city": "Bengaluru", "accepted_cities": ["Bengaluru", "Bangalore"],
                 "willing_to_relocate": False, "remote_ok": True, "onsite_ok": True},
    "authorization": {"citizenship": "India", "authorized_countries": ["India"],
                      "needs_sponsorship_in_india": False},
    "attestations": {"relatives_at_company": False, "outside_business_activities": False,
                     "government_procurement": False},
    "demographics": {"gender": "Male", "ethnicity": "South Asian", "hispanic_or_latino": False,
                     "veteran": False, "disability": False, "lgbtq": False},
    "policy": {"write_free_text": True, "tick_required_consents": True},
}
JOB = {"company": "Zscaler", "title": "Staff Engineer", "location": "Bangalore, IND", "source": "greenhouse"}
TODAY = date(2026, 11, 27)


def field(label, kind="combobox", options=None, required=True, **extra):
    return {"key": extra.pop("key", "q1"), "label": label, "kind": kind,
            "options": options or [], "required": required, **extra}


def one(f, facts=FACTS, job=JOB):
    result = forms.plan([f], facts, job, resume_path="/tmp/r.pdf", today=TODAY)
    for bucket in ("fills", "skipped", "blocked", "write"):
        if result[bucket]:
            return bucket, result[bucket][0]
    raise AssertionError("field vanished")


def value(f, **kw):
    bucket, entry = one(f, **kw)
    assert bucket == "fills", (bucket, entry)
    return entry["value"]


YES_NO = ["Yes", "No"]


# --- classification regressions -----------------------------------------------

@pytest.mark.parametrize("label,concept", [
    ("Will you now or in the future require sponsorship for employment visa status?", "sponsorship"),
    ("Do you, now or in the future, require a work permit, visa, or additional support?", "sponsorship"),
    ("Are you legally authorized to work in the country in which you are applying?", "work_authorization"),
    ("What is the source of your right to work where this role is listed?", "right_to_work_source"),
    ("If you selected Other please tell us how you learned about this job.", "conditional"),
    ("If yes, please advise what support is needed:", "conditional"),
    ("How did you learn about this job?", "how_heard"),
    ("Do you currently work for, or have you previously worked for Zscaler?", "previously_employed"),
    ("Are you currently or have you ever provided services to Fivetran?", "previously_employed"),
    ("Are you currently employed?", "currently_employed"),
    ("To the best of your knowledge, do you have any family members working at Okta?", "relatives"),
    ("Have you been involved in procurement or contract award activities?", "government"),
    ("Do you have any outside business activity(ies) (advisory, consulting)?", "outside_business"),
    ("In what city and state is your primary residence? (e.g. San Jose, CA)", "city_state"),
    ("Location (City)", "location"),
    ("Please specify your preferred location/s", "preferred_locations"),
    ("Are you open for relocation?", "relocation"),
    ("1. What is your current notice period?", "notice_period"),
    ("What is your current CTC?", "current_ctc"),
    ("What is your expected CTC?", "expected_ctc"),
    ("Please indicate your experience in number of years", "total_years"),
    ("How many years of hands-on experience do you have in Agentic AI?", "skill_years"),
    ("Sex", "gender"),
    ("Zscaler Confidential Information", "consent"),
    ("Current Company", "current_company"),
    ("Full name", "full_name"),
    ("Name of the employee who referred you", "referral"),
])
def test_classify_real_labels(label, concept):
    assert forms.classify({"label": label, "kind": "text"}) == concept


def test_related_to_your_experience_is_not_a_relatives_question():
    assert forms.classify({"label": "Is this role related to your experience?", "kind": "text"}) != "relatives"


def test_currently_employed_is_yes_not_never_worked_here():
    assert value(field("Are you currently employed?", options=YES_NO)) == "Yes"


# --- the "with us" regression: must never read as the United States ------------

def test_sponsorship_to_work_with_us_is_not_a_us_question():
    assert value(field("Will you require sponsorship to work with us?", options=YES_NO)) == "No"


def test_authorization_for_the_us_is_no_and_sponsorship_there_is_yes():
    assert value(field("Are you legally authorized to work in the US?", options=YES_NO)) == "No"
    assert value(field("Would you need visa sponsorship to work in the United States?",
                       options=YES_NO)) == "Yes"


def test_india_role_authorization_and_sponsorship():
    assert value(field("Are you legally authorized to work in the country in which you are applying?",
                       options=YES_NO)) == "Yes"
    assert value(field("Do you now or in the future need sponsorship?", options=YES_NO)) == "No"


# --- option matching ------------------------------------------------------------

def test_no_never_matches_not_applicable():
    assert forms.match_option(False, ["Not applicable", "Yes"]) is None


def test_a_bare_yes_will_not_choose_between_two_different_yeses():
    options = ["No", "Yes - I currently work at Databricks", "Yes - Previous Full-Time Employee"]
    assert forms.match_option(True, options) is None
    assert forms.match_option(False, options) == "No"


def test_ranges_pick_the_narrowest_option_containing_the_value():
    options = ["0-2", "2-4", "5-7", "7+"]
    assert forms.match_option(forms.Range(7, "years", "7"), options) == "5-7"
    assert forms.match_option(forms.Range(30, "days", "30 days"),
                              ["Immediate", "15 days", "1 month", "2 months"]) == "1 month"
    assert forms.match_option(forms.Range(50, "lpa", "x"), ["30-40 LPA", "40-50 LPA", "50+ LPA"]) == "40-50 LPA"


def test_more_than_seven_excludes_seven():
    assert forms.match_option(forms.Range(7, "years", "7"), ["Less than 7", "More than 7"]) is None


def test_unmatched_option_blocks_a_required_question_instead_of_coercing():
    bucket, entry = one(field("Are you open for relocation?", options=["Maybe later", "Depends"]))
    assert bucket == "blocked"


# --- answers ------------------------------------------------------------------

def test_identity_and_derived_values():
    assert value(field("First Name", kind="text")) == "Testa"
    assert value(field("Preferred First Name", kind="text")) == "Testa"
    assert value(field("What is your current notice period?", kind="text")) == "30 days"
    assert value(field("Earliest start date", kind="text")) == "27 December 2026"
    assert value(field("What is your current CTC?", kind="text")) == "43 LPA"
    assert value(field("What is your expected CTC?", kind="text")) == "45-50 LPA"
    assert value(field("Home Address", kind="text")).startswith("Flat 1, Block A")


def test_fixed_pay_is_not_answered_from_total_ctc():
    bucket, entry = one(field("What’s your current fixed CTC?", kind="text"))
    assert bucket == "blocked" and "FIXED" in entry["reason"]


def test_pay_in_dollars_is_never_converted():
    bucket, _ = one(field("Expected salary (USD)", kind="text"))
    assert bucket == "blocked"


def test_numeric_pay_field_without_a_unit_blocks():
    bucket, _ = one(field("Current CTC", kind="number"))
    assert bucket == "blocked"
    assert value(field("Current CTC (in lakhs)", kind="number")) == "43"


def test_attestations_answer_no():
    assert value(field("Do you have any family members working at Okta?", options=YES_NO)) == "No"
    assert value(field("Have you been involved in procurement or contract award activities?",
                       options=YES_NO)) == "No"


def test_former_employer_question_parks_when_you_worked_there():
    job = {**JOB, "company": "Zeta"}
    bucket, entry = one(field("Have you previously worked for Zeta?", options=YES_NO), job=job)
    assert bucket == "blocked" and "worked here" in entry["reason"]


def test_relocation_no_but_onsite_yes_for_a_bangalore_role():
    assert value(field("Are you open for relocation?", options=YES_NO)) == "No"
    assert value(field("Are you comfortable working from office 3 days a week?", options=YES_NO)) == "Yes"


def test_onsite_for_a_role_elsewhere_blocks():
    bucket, _ = one(field("Are you comfortable working onsite?", options=YES_NO),
                    job={**JOB, "location": "Pune, India"})
    assert bucket == "blocked"


def test_demographics_use_the_answers_on_file():
    assert value(field("Gender", options=["Decline To Self Identify", "Female", "Male"])) == "Male"
    assert value(field("Race", options=["White", "Asian", "Decline To Self Identify"],
                       section="demographic")) == "Asian"
    assert value(field("VeteranStatus", options=["I don't wish to answer",
                       "I identify as one or more of the classifications of a protected veteran",
                       "I am not a protected veteran"], section="demographic", hint="veteran")) \
        == "I am not a protected veteran"


def test_race_checkbox_group_ticks_south_asian_only():
    options = ["East Asian (including Chinese, Japanese, Korean)",
               "South Asian (including Bangladeshi, Indian, Nepali, Pakistani)",
               "Southeast Asian (including Filipino)", "White", "Prefer not to answer"]
    picked = value(field("Which of the following describes your race?", kind="checkbox",
                         options=options, section="demographic", required=False))
    assert picked == ["South Asian (including Bangladeshi, Indian, Nepali, Pakistani)"]


def test_optional_demographic_without_an_answer_stays_blank():
    facts = {**FACTS, "demographics": {}}
    bucket, _ = one(field("Gender", options=["Male", "Female", "Decline"], required=False), facts=facts)
    assert bucket == "skipped"


def test_required_consent_is_ticked_optional_marketing_consent_is_not():
    assert value(field("I acknowledge and agree to the processing of my personal data",
                       kind="checkbox", options=["I acknowledge"])) == ["I acknowledge"]
    bucket, _ = one(field("By checking this box, you consent to Okta using your data to email you",
                          kind="checkbox", options=["Yes"], required=False))
    assert bucket == "skipped"


def test_consent_is_refused_when_the_policy_says_so():
    facts = {**FACTS, "policy": {"tick_required_consents": False}}
    bucket, _ = one(field("I agree to the privacy policy", kind="checkbox", options=["I Agree"]),
                    facts=facts)
    assert bucket == "blocked"


def test_prose_needs_writing_and_optional_prose_is_left_blank():
    assert one(field("Why do you want to join us?", kind="textarea"))[0] == "write"
    assert one(field("Why do you want to join us?", kind="textarea", required=False))[0] == "skipped"
    written = forms.plan([field("Why do you want to join us?", kind="textarea", key="w1")], FACTS, JOB,
                         written={"w1": "Because."})
    assert written["fills"][0]["value"] == "Because." and written["complete"]


def test_unknown_required_blocks_unknown_optional_skips():
    assert one(field("Have you ever been convicted of a felony?", options=YES_NO))[0] == "blocked"
    assert one(field("Favourite colour", kind="text", required=False))[0] == "skipped"


def test_a_plan_is_complete_only_when_nothing_blocks():
    result = forms.plan([field("First Name", kind="text", key="a"),
                         field("Have you ever been convicted?", options=YES_NO, key="b")],
                        FACTS, JOB, today=TODAY)
    assert not result["complete"]


# --- the real Greenhouse forms --------------------------------------------------

def gh(name, job=None):
    schema = json.loads((FIXTURES / name).read_text())
    fields = greenhouse.fields_from_schema(schema)
    return fields, forms.plan(fields, FACTS, job or JOB, resume_path="/tmp/r.pdf", today=TODAY)


def by_label(result, needle):
    for bucket in ("fills", "skipped", "blocked", "write"):
        for entry in result[bucket]:
            if needle.lower() in entry["label"].lower():
                return bucket, entry
    raise KeyError(needle)


def test_zscaler_form():
    _, result = gh("greenhouse_zscaler_5267221007.json")
    assert by_label(result, "Sex")[1]["value"] == "Male"
    assert by_label(result, "procurement")[1]["value"] == "No"
    assert by_label(result, "Confidential Information")[1]["value"] == ["I Agree"]
    assert by_label(result, "Privacy Policy")[1]["value"] == ["I Agree"]
    assert by_label(result, "previously worked for Zscaler")[1]["value"] == "No, I have never worked for Zscaler"
    assert by_label(result, "learn about this job")[1]["value"] == ["Zscaler Careers Page"] \
        or by_label(result, "learn about this job")[0] == "fills"
    assert by_label(result, "Current Title")[1]["value"] == "Associate Vice President"
    assert by_label(result, "If you selected Other")[0] == "skipped"
    assert not result["blocked"] and not result["write"]


def test_twilio_form():
    _, result = gh("greenhouse_twilio_8319434.json", job={**JOB, "company": "Twilio",
                                                          "location": "Remote - India"})
    assert by_label(result, "source of your right to work")[1]["value"] == \
        "Citizen or permanent resident where this role is listed"
    assert by_label(result, "Self-Identification of Gender")[1]["value"] == ["Male"]
    assert by_label(result, "hear about Twilio")[1]["value"] == ["Careers Website"]


def test_okta_form():
    _, result = gh("greenhouse_okta_8358096.json", job={**JOB, "company": "Okta"})
    assert by_label(result, "family members")[1]["value"] == "No"
    assert by_label(result, "outside business")[1]["value"] == "No"
    assert by_label(result, "employed by Okta")[1]["value"] == "No"
    assert by_label(result, "Race")[1]["value"] == "Asian"
    assert by_label(result, "Veteran")[1]["value"] == "I am not a protected veteran"
    assert by_label(result, "consent to Okta using your data")[0] == "skipped"
    assert by_label(result, "processing of my personal data")[1]["value"] == ["I acknowledge"]


def test_jazzx_form_fills_pay_and_takes_agentic_years_only_from_the_table():
    _, result = gh("greenhouse_jazzx-ai_5476595008.json", job={**JOB, "company": "JazzX AI"})
    assert by_label(result, "current CTC")[1]["value"] == "43 LPA"
    assert by_label(result, "expected CTC")[1]["value"] == "45-50 LPA"
    assert by_label(result, "notice period")[1]["value"] == "30 days"
    assert by_label(result, "Agentic")[0] == "blocked"         # never estimated by the model


def test_fivetran_form_fills_the_address():
    _, result = gh("greenhouse_fivetran_8036626003.json", job={**JOB, "company": "Fivetran"})
    assert by_label(result, "Address Line 1")[1]["value"] == "Flat 1, Block A"
    assert by_label(result, "Postal")[1]["value"] == "560001"
    assert by_label(result, "provided services to Fivetran")[1]["value"] == "No"
    assert by_label(result, "By submitting this application")[1]["value"] == "Acknowledge/Confirm"
    assert by_label(result, "Preferred Pronoun")[0] == "skipped"


@pytest.mark.parametrize("name", sorted(p.name for p in FIXTURES.glob("greenhouse_*.json")))
def test_every_real_form_plans_without_error_and_only_picks_real_options(name):
    fields, result = gh(name)
    options = {f["key"]: f.get("options") for f in fields}
    for entry in result["fills"]:
        choices = options.get(entry["key"])
        if choices:
            values = entry["value"] if isinstance(entry["value"], list) else [entry["value"]]
            assert all(v in choices for v in values), (entry["label"], entry["value"])


# --- regressions from the first full dry run (2026-11-27) ----------------------

@pytest.mark.parametrize("label,concept", [
    ("How many years have you worked on distributed systems or data platforms?", "skill_years"),
    ("Do you have at least 6 months of experience using AI-assisted coding tools like GitHub Copilot?",
     "unknown"),
    ("Number of years of experience", "total_years"),
    ("Have you worked for Okta before?", "previously_employed"),
    ("GitHub URL", "github"),
    ("Portfolio or personal website URL", "website"),
])
def test_dry_run_misreadings_stay_fixed(label, concept):
    assert forms.classify({"label": label, "kind": "text"}) == concept


def test_number_inputs_get_bare_numbers():
    assert value(field("Current Notice period (in days)", kind="number")) == "30"
    assert value(field("Number of years of experience", kind="number")) == "7"


def test_fixed_pay_uses_ctc_when_all_of_it_is_fixed():
    facts = {**FACTS, "compensation": {**FACTS["compensation"], "fixed_equals_total": True}}
    assert value(field("What’s your current fixed CTC?", kind="text"), facts=facts) == "43 LPA"
    assert value(field("What’s your expected fixed CTC?", kind="text"), facts=facts) == "45-50 LPA"


# --- Nexla / EarnIn dry run, 2026-11-27 ----------------------------------------

def test_backend_engineering_years_are_total_years():
    f = field("How many years of professional backend software engineering experience do you have?",
              options=["Less than 4 years", "4–8 years", "8+ years"])
    assert forms.classify(f) == "total_years"
    assert value(f) == "4–8 years"


def test_skill_years_come_from_the_table_and_land_in_range_options():
    facts = {**FACTS, "work": {**FACTS["work"], "skill_years": {"backend": 7, "java": 7, "go": 1}}}
    q = field("How many years of experience do you have in Backend Development?",
              options=["Less than 3 years", "3–5 years", "5–8 years", "8+ years"])
    assert value(q, facts=facts) == "5–8 years"
    assert value(field("How many years of experience do you have in Java?", kind="text"),
                 facts=facts) == "7"
    assert value(field("How many years of Golang experience do you have?", kind="text"),
                 facts=facts) == "1"


def test_a_model_written_years_number_is_never_used():
    # 2026-11-27: the model wrote "5" years of backend (he has 7) and it passed the
    # resume check because a 5 appears elsewhere on the resume.
    f = field("How many years have you worked on distributed systems or data platforms?",
              options=["Less than 3 years", "3–5 years", "5–8 years", "8+ years"], key="q9")
    result = forms.plan([f], FACTS, JOB, resume_path="/tmp/r.pdf", written={"q9": "2"}, today=TODAY)
    assert not result["fills"] and not result["write"]
    assert "skill_years" in result["blocked"][0]["reason"]


def test_a_question_about_two_skills_is_not_answered_from_one():
    facts = {**FACTS, "work": {**FACTS["work"], "skill_years": {"java": 7}}}
    bucket, _ = one(field("Years of experience in Java and Kafka?", kind="text"), facts=facts)
    assert bucket == "blocked"


def test_india_national_is_a_yes_and_another_nationality_a_no():
    assert forms.classify(field("Are you an India national?")) == "citizenship"
    assert value(field("Are you an India national?", options=YES_NO)) == "Yes"
    assert value(field("Are you a US national?", options=YES_NO)) == "No"
    assert value(field("What is your nationality?", options=["Indian", "Other"])) == "Indian"


def test_able_to_work_in_a_country_is_work_authorization():
    # Zeta Global, 2026-11-29: parked as "question not recognised".
    us = field("Are you able to work in the United States?", options=YES_NO)
    assert forms.classify(us) == "work_authorization"
    assert value(us) == "No"
    assert value(field("Are you able to work in India?", options=YES_NO)) == "Yes"
    # No country named: an office or schedule question, not authorization.
    assert forms.classify(field("Are you able to work in our Bangalore office 3 days a week?",
                                options=YES_NO)) != "work_authorization"


def test_passport_country_is_his_citizenship_as_a_country():
    # Supabase, 2026-11-29: a required "Passport Country" text field.
    f = field("Passport Country", kind="text")
    assert forms.classify(f) == "citizenship"
    assert value(f) == "India"
    assert value(field("Nationality", kind="text")) == "Indian"


def test_working_status_in_india_states_citizenship():
    f = field("What is your working status in India?", kind="text")
    assert forms.classify(f) == "work_status"
    assert value(f).startswith("Indian citizen, authorized to work in India")
    bucket, _ = one(field("What is your working status in the United States?", kind="text"))
    assert bucket == "blocked"


def test_interview_recording_notice_is_a_consent():
    label = ("The interview may be recorded in various formats, including audio, video, and/or "
             "transcript, and reviewed by EarnIn's hiring team for internal evaluation purposes only.")
    assert forms.classify(field(label)) == "consent"
    assert value(field(label, options=["Yes", "No"])) == "Yes"


def test_saved_answers_win_and_pick_a_real_option():
    facts = {**FACTS, "answers": [
        {"question": r"which jvm languages", "answer": "Java"},
        {"question": r"previously applied to a role at earnin", "answer": "No"}]}
    jvm = field("Which JVM languages have you used professionally in production systems?",
                options=["Java", "Kotlin", "Scala", "None of the above"])
    assert value(jvm, facts=facts) == "Java"
    assert value(field("Have you previously applied to a role at EarnIn?", options=YES_NO),
                 facts=facts) == "No"
    bucket, _ = one(field("Have you previously applied to a role at EarnIn?", options=YES_NO))
    assert bucket == "blocked"


def test_a_saved_answer_that_is_not_an_option_blocks():
    facts = {**FACTS, "answers": [{"question": r"which jvm languages", "answer": "Clojure"}]}
    bucket, _ = one(field("Which JVM languages have you used?", options=["Java", "Kotlin"]), facts=facts)
    assert bucket == "blocked"


def test_a_saved_number_of_years_lands_in_the_forms_range():
    facts = {**FACTS, "answers": [{"question": r"years .{0,30}distributed systems", "answer": 4}]}
    f = field("How many years have you worked on distributed systems or data platforms?",
              options=["Less than 3 years", "3–5 years", "5–8 years", "8+ years"])
    assert value(f, facts=facts) == "3–5 years"
    assert value(field("Years of experience with distributed systems?", kind="text"), facts=facts) == "4"


def test_located_in_or_relocate_to_your_own_city_is_yes():
    label = ("Are you located in, or able to relocate to, Bengaluru for a hybrid role required to be "
             "in office 3 days a week?")
    assert forms.classify(field(label)) == "relocation"
    assert value(field(label, options=YES_NO)) == "Yes"
    assert value(field("Are you open for relocation?", options=YES_NO)) == "No"
    assert value(field("Are you willing to relocate to Pune?", options=YES_NO)) == "No"
    assert value(field("Are you located in or willing to relocate to the city of this role?",
                       options=YES_NO)) == "Yes"


@pytest.mark.parametrize("label,answer", [
    ("Do you have at least 4 years of relevant Engineering experience? ", "Yes"),
    ("Do you have a minimum of 7 years of professional experience?", "Yes"),
    ("Do you have more than 7 years of experience?", "No"),
    ("Do you have at least 10 years of software engineering experience?", "No"),
])
def test_minimum_career_years_questions(label, answer):
    assert forms.classify(field(label)) == "min_years"
    assert value(field(label, options=YES_NO)) == answer


def test_minimum_years_with_one_skill_is_not_career_length():
    assert forms.classify(field("Do you have at least 5 years of experience with Rust?")) != "min_years"
    assert forms.classify(field("Do you have at least 6 months of experience using AI tools?")) != "min_years"


def test_education_start_year_comes_from_the_file_or_blocks():
    f = {"key": "start-year--0", "label": "Start date year", "kind": "number", "required": True,
         "options": [], "hint": "education_start_year"}
    assert one(f)[0] == "blocked"
    facts = {**FACTS, "education": {**FACTS["education"], "start_year": 2015}}
    assert value(f, facts=facts) == "2015"


def test_overall_software_engineering_years_are_total_years():
    q = field("How many years of overall professional software engineering experience do you have?",
              options=["0-5 years", "6-10 years", "10+ years"])
    assert value(q) == "6-10 years"


def test_a_list_marker_before_an_option_is_ignored():
    hybrid = field("Would you be comfortable working in a hybrid mode, with 2–3 days a week "
                   "working from the office?", options=["- Yes", "- No"])
    assert forms.match_option(True, ["- Yes", "- No"]) == "- Yes"
    assert forms.match_option("Built it", ["-Built it", "-Did not"]) == "-Built it"
    assert value(hybrid) == "- Yes"


def test_a_saved_fractional_year_count_never_rounds_up():
    facts = {**FACTS, "answers": [{"question": r"years\b.{0,80}\b(llm|ai agents?)\b.{0,80}\bproduction\b",
                                   "answer": 1.5}]}
    q = field("How many years of hands-on experience do you have building and deploying LLM-based "
              "applications or AI agents in a production environment used by customers?",
              options=["- 2+ years", "- 1–2 years", "- Less than 1 year", "- No production experience"])
    assert value(q, facts=facts) == "- 1–2 years"
