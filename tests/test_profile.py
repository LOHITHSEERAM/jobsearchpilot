"""The scoring profile must be a projection of the resume, never a second copy.

The regression these guard against: by 2026-11-22 the hand-written profile in
scorer.py had no Kotak Mahindra Bank, still called Zeta the current role, claimed
he was "serving notice", filed Jeeves under PayPal when the resume has it under
Zeta, and asserted metrics that appear nowhere in the resume. The scorer was
ranking jobs against a career he could not evidence.
"""

import os

import pytest

from pilot import profile, resume, scorer

# The real master: the tests that read it skip on any other machine.
MASTER = os.path.expanduser("~/Sai_Lohith_Seeram_Resume.typ")

SOURCE = '''#set text(size: 10pt)
#align(center)[#text(size: 23pt, weight: 700)[Sai Lohith Seeram]]

#section("Professional Summary")
Senior backend engineer with *7 years* building distributed systems.

#section("Technical Skills")
*Languages and Frameworks:* Java, Go (Golang), Python \\
*Cloud and Infrastructure:* Kubernetes, Kafka, AWS

#section("Work Experience")

#job("Kotak Mahindra Bank (Kotak 811)", "Associate Vice President", "Sep 2026 - Present", "Bangalore, India")

- Diagnosed recurring pod restarts and replaced an unbounded cache

#job("Zeta", "Senior Software Engineer", "Aug 2024 - Aug 2026", "Hyderabad, India")

- *NEO, an AI Agent Orchestration Platform:* Architected the orchestration engine
- Integrated *45+ tools* via MCP

#section("Education")
Bachelor of Engineering | Gandhi Institute | 2019

#section("Projects")
- *Arqly* (#link("https://arqly.dev")[arqly.dev]): a system-design learning platform.
'''


@pytest.fixture
def doc():
    return resume.parse(SOURCE)


def test_profile_lists_every_employer_with_dates(doc):
    text = profile.from_resume(doc)
    assert "Kotak Mahindra Bank (Kotak 811), Associate Vice President, Sep 2026 - Present" in text
    assert "Zeta, Senior Software Engineer, Aug 2024 - Aug 2026" in text


def test_most_recent_employer_comes_first(doc):
    text = profile.from_resume(doc)
    assert text.index("Kotak") < text.index("Zeta")


def test_bullets_are_attributed_to_the_employer_they_belong_to(doc):
    """The old profile filed Jeeves and the health system under PayPal when the
    resume had them under Zeta."""
    text = profile.from_resume(doc)
    kotak, zeta = text.index("Kotak Mahindra"), text.index("Zeta, Senior")
    assert kotak < text.index("Diagnosed recurring pod restarts") < zeta
    assert zeta < text.index("Architected the orchestration engine")


def test_typst_markup_never_reaches_the_model(doc):
    text = profile.from_resume(doc)
    for artifact in ["#job(", "#section(", "#link(", "#text(", "#align(", "\\\\"]:
        assert artifact not in text, artifact
    assert "*45+ tools*" not in text
    assert "45+ tools" in text


def test_link_text_survives_but_the_url_does_not(doc):
    text = profile.from_resume(doc)
    assert "arqly.dev" in text
    assert "https://" not in text


def test_skills_and_education_are_carried_through(doc):
    text = profile.from_resume(doc)
    assert "Go (Golang)" in text and "Kubernetes" in text
    assert "Gandhi Institute" in text


def test_preferences_are_configuration_not_resume_content(doc):
    """What the candidate WANTS is not derivable from what they have DONE."""
    text = profile.from_resume(doc, preferences="Only Go roles.\n")
    assert text.endswith("WHAT THE CANDIDATE IS LOOKING FOR\nOnly Go roles.\n")
    assert "LOOKING FOR" not in profile.from_resume(doc), "none written, none invented"


def test_preferences_come_from_applicant_yaml():
    """tests/fixtures: the made-up candidate's resume and applicant.yaml."""
    text = profile.load()
    assert "Testa Candidate. Based in Bengaluru, India." in text
    assert "Domains that fit: payments, observability." in text


# --- the live master, and the wiring --------------------------------------

@pytest.mark.skipif(not os.path.exists(MASTER), reason="master resume not present")
def test_live_profile_tracks_the_real_resume():
    text = profile.load(MASTER)
    assert "Kotak" in text, "current employer missing from the scoring profile"
    assert "serving notice" not in text
    # Claims the old static profile invented that the resume cannot evidence.
    for invented in ["Prophet", "UTCP", "hallucinations 40"]:
        assert invented not in text, f"profile asserts {invented!r}, absent from the resume"


def test_scorer_uses_the_derived_profile_and_never_a_stand_in(monkeypatch):
    monkeypatch.setattr(profile, "load", lambda *a, **k: "DERIVED PROFILE\n")
    assert "DERIVED PROFILE" in scorer.system_blocks()[0]["text"]

    def boom(*a, **k):
        raise FileNotFoundError("no resume")

    monkeypatch.setattr(profile, "load", boom)
    # No resume, no scoring. A static stand-in profile used to rank every job
    # for one specific engineer, whoever was running the pilot.
    with pytest.raises(FileNotFoundError):
        scorer.system_blocks()


def test_home_city_is_read_from_the_masthead_not_hardcoded():
    """The scorer was told "Hyderabad" while the resume said Bangalore. This
    module's whole purpose is that the two cannot disagree."""
    doc = {"preamble": '''
      text(size: 23pt, weight: 700)[Sai Lohith Seeram]
      [lohithseeram\\@gmail.com] + dot + [+91-8919128568],
      [Bangalore, India] + dot + link("https://x")[x],
    '''}
    assert profile.candidate_home(doc) == "Bangalore, India"


def test_home_city_falls_back_rather_than_guessing_a_city():
    assert profile.candidate_home({"preamble": "no contact block here"}) == "India"


def test_the_real_resume_profile_states_the_real_home_city():
    if not os.path.exists(MASTER):
        pytest.skip("master resume not present")
    doc = resume.load(MASTER)
    assert profile.candidate_home(doc).endswith(", India")
    header = profile.from_resume(doc).split("SUMMARY")[0]
    assert profile.candidate_home(doc) in header
