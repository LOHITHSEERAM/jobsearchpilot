"""The gate that runs before a resume is ever generated.

Fixtures below are shaped like the real payloads measured on 2026-11-22:
Greenhouse's per-job `?questions=true` returns the full form; Lever and Ashby
return structural fields only.
"""

import pytest

from pilot import filter as jobfilter
from pilot import knockout


def q(label, required=True, type_="input_text"):
    return {"label": label, "required": required, "fields": [{"type": type_}]}


# Trimmed from the live Razorpay posting: 16 required questions, including CTC.
GREENHOUSE_FORM = [
    q("First Name"), q("Last Name"), q("Email"), q("Phone"),
    q("Resume/CV", type_="input_file"),
    q("Total Years of Experience"),
    q("Please mention your current CTC (fixed + variable) ?"),
    q("Notice period / when can you join?"),
]

US_FORM = GREENHOUSE_FORM + [
    q("Will you now or in the future require sponsorship for employment visa "
      "status?", type_="multi_value_single_select"),
]


class FakeJob:
    def __init__(self, location, jd_text="", title="Senior Software Engineer"):
        self.location, self.jd_text, self.title = location, jd_text, title
        self.company, self.posted_at = "Acme", "2026-11-20"


# --- the verdict ----------------------------------------------------------

def test_india_posting_with_a_clean_form_is_answerable():
    v = knockout.classify(location="Hyderabad, India", questions=GREENHOUSE_FORM)
    assert v["verdict"] == knockout.ANSWERABLE
    assert v["form_was_read"] is True
    assert v["blockers"] == []


def test_required_sponsorship_question_on_a_foreign_role_is_a_hard_no():
    """The only documented auto-reject path: answered on the form, before any
    resume is read. 90.7% of US engineering forms ask this."""
    v = knockout.classify(location="Remote", jd_text="Join our distributed team.",
                          questions=US_FORM)
    assert v["verdict"] == knockout.HARD_NO
    assert any("sponsorship" in b for b in v["blockers"])


def test_sponsorship_question_is_only_an_answerable_note_for_an_india_role():
    v = knockout.classify(location="Bengaluru, India", questions=US_FORM)
    assert v["verdict"] == knockout.ANSWERABLE
    assert any("sponsorship" in m for m in v["must_answer"])


def test_authorisation_wall_in_jd_text_blocks_even_without_a_form():
    v = knockout.classify(
        location="Remote",
        jd_text="Candidates must be legally authorized to work in the United States.")
    assert v["verdict"] == knockout.HARD_NO


def test_security_clearance_question_blocks():
    v = knockout.classify(location="Remote",
                          questions=[q("Do you hold an active security clearance?")])
    assert v["verdict"] == knockout.HARD_NO


def test_no_form_and_no_india_signal_is_unknown_not_answerable():
    """Never report a verdict the data cannot support. Lever and Ashby expose no
    form, so a foreign-tagged posting from them is genuinely undecided."""
    v = knockout.classify(location="Remote", jd_text="We are a global team.")
    assert v["verdict"] == knockout.UNKNOWN


def test_structured_country_from_lever_counts_as_india():
    v = knockout.classify(location="Remote", structured={"country": "IN"})
    assert v["verdict"] == knockout.ANSWERABLE


def test_required_ctc_and_notice_questions_are_surfaced_for_preparation():
    """These are hard search filters on the Indian portals too, so the number
    given here must match the portal profile."""
    v = knockout.classify(location="Pune, India", questions=GREENHOUSE_FORM)
    joined = " ".join(v["must_answer"]).lower()
    assert "ctc" in joined
    assert "notice period" in joined


def test_masters_degree_gate_blocks():
    v = knockout.classify(location="Hyderabad, India",
                          jd_text="A Master's degree in Computer Science is required.")
    assert v["verdict"] == knockout.HARD_NO


def test_should_tailor_refuses_only_hard_no():
    assert not knockout.should_tailor({"verdict": knockout.HARD_NO})
    assert knockout.should_tailor({"verdict": knockout.UNKNOWN})
    assert knockout.should_tailor({"verdict": knockout.ANSWERABLE})


# --- the filter this replaces ---------------------------------------------

def test_worldwide_and_eor_roles_are_no_longer_silently_dropped():
    """The old rule needed the literal words 'remote' AND 'india' in the
    location string, so these all failed."""
    assert jobfilter.location_ok("Remote - Worldwide")
    assert jobfilter.location_ok("Remote (APAC)")
    assert jobfilter.location_ok(
        "Remote", "We hire globally through an employer of record.")


def test_country_locked_remote_is_now_rejected():
    """The old rule admitted these: 'Remote' with no India signal passed only if
    'india' appeared, but a US-locked posting mentioning an India office slipped
    through. Only ~0.2% of remote US postings sponsor."""
    assert not jobfilter.location_ok("Remote (US)")
    assert not jobfilter.location_ok("Remote", "US-based candidates only.")
    assert not jobfilter.location_ok(
        "Remote", "Must be authorized to work in the United States. "
                  "We also have an office in India.")


def test_target_cities_still_pass():
    for city in ["Hyderabad, India", "Bengaluru", "Secunderabad", "Bangalore, KA"]:
        assert jobfilter.location_ok(city), city


def test_filter_is_not_widened_to_every_indian_city():
    """The target list is Hyderabad / Bengaluru / remote, not all of India.
    Loosening the eligibility rule must not quietly change that."""
    assert not jobfilter.location_ok("Pune")
    assert not jobfilter.location_ok("Chennai, India")


def test_location_rule_reads_jd_text_through_apply_rules():
    import datetime
    jobs = [FakeJob("Remote", "Open to candidates anywhere in APAC.",
                    title="Senior Backend Engineer"),
            FakeJob("Remote", "Must be authorized to work in the United States.",
                    title="Senior Platform Engineer")]
    survivors, rejections = jobfilter.apply_rules(jobs, datetime.date(2026, 11, 22))
    assert len(survivors) == 1
    assert survivors[0].title == "Senior Backend Engineer"
    assert rejections[0][1] == "location"


# --- degree gate: every string below is from a REAL posting that the first
# --- version of DEGREE_WALL_RE wrongly blocked on 2026-11-23.

FALSE_POSITIVES = [
    ("Target", "Experience with distributed systems.\n\nRequired qualifications: 7 years"),
    ("Wells Fargo", "Build agentic AI platforms.\n\n\xa0\n\nRequired Qualifications:\n5+ years"),
    ("Northern Trust", "Own large-scale systems.\n\nRequired: strong Java"),
    ("Instabase", "Design backend systems. \nRequired skills include Go"),
    ("Target-2", "Familiarity with firmware programming and control languages as required"),
    ("Neuron7", "Required Qualifications\nBachelor's or master's in Computer Science"),
]


@pytest.mark.parametrize("name,jd", FALSE_POSITIVES, ids=[n for n, _ in FALSE_POSITIVES])
def test_degree_gate_does_not_fire_on_real_postings_it_wrongly_blocked(name, jd):
    v = knockout.classify(location="Bengaluru, India", jd_text=jd)
    assert v["verdict"] == knockout.ANSWERABLE, v["blockers"]


@pytest.mark.parametrize("jd", [
    "A Master's degree in Computer Science is required.",
    "PhD required in machine learning.",
    "Requires a Master's in Computer Science or related field.",
    "M.Tech is mandatory for this role.",
    "M.S. in Computer Science required.",
])
def test_degree_gate_still_blocks_a_real_postgraduate_wall(jd):
    v = knockout.classify(location="Bengaluru, India", jd_text=jd)
    assert v["verdict"] == knockout.HARD_NO, jd


def test_a_bachelors_alternative_is_not_a_wall():
    """'Bachelor's or master's ... required' admits a bachelor's."""
    for jd in ["Bachelor's or Master's degree in CS required.",
               "Bachelor's degree or PhD required."]:
        v = knockout.classify(location="Bengaluru, India", jd_text=jd)
        assert v["verdict"] == knockout.ANSWERABLE, jd


def test_the_one_true_positive_from_that_run_still_blocks():
    v = knockout.classify(
        location="Remote",
        jd_text="Applicants must be authorized to work in the United States.")
    assert v["verdict"] == knockout.HARD_NO
