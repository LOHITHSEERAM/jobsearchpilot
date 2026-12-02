"""Everything about the candidate comes from their own files - applicant.yaml,
the master resume, scoring-examples.md - so the pilot can run for anyone.

Until 2026-12-02 the cities, years thresholds, search keywords, preferences,
scoring examples, resume path, PDF name check and employer count were written
into the code for one engineer, and a missing resume silently scored jobs
against his hand-written profile.
"""
import pytest

from pilot import applicant, cli, contract, resume, scorer
from pilot.sources import amazon, eightfold, naukri

HOME = {"city": "Bengaluru", "state": "Karnataka", "country": "India"}


def facts(*cities, **extra):
    return {"address": HOME, "location": {"accepted_cities": list(cities)}, **extra}


# --- cities -------------------------------------------------------------------

def test_accepted_cities_add_the_other_names_postings_use():
    assert applicant.accepted_cities(facts("Bengaluru")) == ["bengaluru", "bangalore", "blr"]
    assert applicant.accepted_cities(facts("Gurgaon", "Pune")) == ["gurgaon", "pune", "gurugram"]
    assert applicant.accepted_cities({}) == []


def test_each_city_is_searched_once_under_the_spelling_on_file():
    assert applicant.search_cities(facts("Bengaluru", "Bangalore", "Pune")) == ["Bengaluru", "Pune"]


def test_the_home_city_is_searched_by_its_full_address():
    assert applicant.search_places(facts("Bangalore", "Pune")) == [
        "Bengaluru, Karnataka, India", "Pune, India"]


def test_naukri_searches_each_city_under_its_own_url_spelling():
    assert naukri.search_cities(facts("Bengaluru", "Bangalore")) == ["bangalore"]
    assert naukri.search_cities(facts("Navi Mumbai", "Gurugram")) == ["navi-mumbai", "gurgaon"]
    assert naukri.search_terms(applicant.settings()) == [
        "senior backend engineer", "ai platform engineer", "sde 3"]


def test_microsoft_searches_the_first_city_and_india_without_one():
    assert eightfold.search_location(facts("Pune")) == "Pune, India"
    assert eightfold.search_location({}) == "India"


def test_amazon_searches_the_accepted_cities_unless_the_token_names_one(monkeypatch):
    seen = []

    class Client:
        def get(self, url, params):
            seen.append(params.get("normalized_city_name[]"))

            class Response:
                def raise_for_status(self):
                    pass

                def json(self):
                    return {"jobs": [], "hits": 0}
            return Response()

    amazon.fetch("/software-development", "Amazon", client=Client())
    amazon.fetch("Chennai/software-development", "Amazon", client=Client())
    assert seen == [["Bengaluru", "Hyderabad"], ["Chennai"]]


# --- years and the scorer -----------------------------------------------------

def test_the_years_ceiling_follows_the_candidates_years():
    text = scorer.rubric(4)
    assert "The candidate has 4 years." in text
    assert "Asks for 5 years or fewer: no penalty" in text
    assert "Asks for 6 or 7 years: cap the final score at 75" in text
    assert "Asks for 8 or more years: cap the final score at 55" in text


def test_scoring_needs_the_years_on_file(monkeypatch):
    monkeypatch.setattr(applicant, "settings", lambda: {})
    with pytest.raises(applicant.ApplicantError, match="total_years"):
        scorer.system_blocks()


def test_scoring_examples_are_the_candidates_own_file(tmp_path, monkeypatch):
    examples = tmp_path / "scoring-examples.md"
    examples.write_text("<!-- for the person editing this -->\nEXAMPLE 1\nA worked example.\n")
    monkeypatch.setattr(scorer, "EXAMPLES_PATH", examples)
    text = scorer.system_blocks()[0]["text"]
    assert "EXAMPLE 1\nA worked example." in text
    assert "for the person editing this" not in text


def test_without_examples_the_rubric_scores_alone_and_still_caches(tmp_path, monkeypatch):
    """A new candidate's first run: no scoring-examples.md. The prefix still
    clears Sonnet 5.5's 512-token cache minimum (~4 characters a token)."""
    monkeypatch.setattr(scorer, "EXAMPLES_PATH", tmp_path / "none.md")
    text = scorer.system_blocks()[0]["text"]
    assert "EXAMPLE" not in text
    assert len(text) > 2100


def test_the_committed_template_is_not_one_persons_voice():
    text = scorer.calibration(scorer.ROOT / "scoring-examples.example.md")
    assert "EXAMPLE 10" in text
    for word in (" he ", " his ", " him", "Jeeves"):
        assert word not in text, word


# --- the resume ---------------------------------------------------------------

def test_the_example_resume_parses_compiles_and_passes_the_contract(tmp_path):
    """resume.example.typ is where a new candidate starts. If it stops parsing,
    or its two-page cut fails the contract, they are stuck before their first run."""
    import shutil
    import subprocess

    from pilot import fit, profile
    if shutil.which("typst") is None:
        pytest.skip("typst binary not installed")
    pytest.importorskip("pypdf")
    doc = resume.load(scorer.ROOT / "resume.example.typ")
    assert profile.candidate_name(doc) == "Firstname Lastname"
    assert profile.candidate_home(doc) == "Bengaluru, India"
    assert len(doc["jobs"]) == 2 and len(resume.bullets(doc)) == 7
    text, _ = fit.cut(doc)
    source = tmp_path / "Firstname_Lastname_Resume.typ"
    source.write_text(text)
    subprocess.run(["typst", "compile", str(source)], check=True, capture_output=True)
    assert contract.check(source.with_suffix(".pdf"), contract.record(doc)) == []


def test_the_contract_expects_the_masters_name_and_employers():
    doc = resume.load(cli.resume_source())
    assert contract.record(doc) == ("Testa Candidate", 2)
    assert contract.master_record() == ("Testa Candidate", 2)


def test_there_is_no_default_resume(monkeypatch):
    monkeypatch.delenv("PILOT_RESUME")
    with pytest.raises(RuntimeError, match="PILOT_RESUME"):
        cli.resume_source()


# --- `pilot` refuses to search for nobody ------------------------------------

def test_a_set_up_machine_passes(monkeypatch):
    assert cli.setup_problems("run") == []
    assert cli.setup_problems("serve") == []


def test_the_search_stops_without_applicant_yaml(tmp_path, monkeypatch):
    monkeypatch.setattr(applicant, "PATH", tmp_path / "applicant.yaml")
    problems = cli.setup_problems("fetch")
    assert len(problems) == 1 and "applicant.yaml not found" in problems[0]


def test_the_search_stops_without_cities_or_years(tmp_path, monkeypatch):
    path = tmp_path / "applicant.yaml"
    path.write_text("identity: {first_name: A, last_name: B, email: a@b.co, phone: '1'}\n")
    monkeypatch.setattr(applicant, "PATH", path)
    assert cli.setup_problems("filter") == ["applicant.yaml has no location.accepted_cities",
                                            "applicant.yaml has no work.total_years"]


def test_scoring_stops_without_the_resume(tmp_path, monkeypatch):
    monkeypatch.delenv("PILOT_RESUME")
    assert cli.setup_problems("score") == [
        "PILOT_RESUME is not set: in .env, point it at your master resume (.typ)"]
    monkeypatch.setenv("PILOT_RESUME", str(tmp_path / "gone.typ"))
    assert "does not exist" in cli.setup_problems("run")[0]
