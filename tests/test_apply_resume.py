"""Which resume an application attaches."""
import os
import time

import pytest

from pilot import apply, cli, contract

FACTS = {"identity": {"first_name": "Testa", "last_name": "Person"},
         "policy": {"resume": "tailored_or_master"}}
JOB = {"id": 1, "company": "Acme", "title": "Senior Engineer"}


@pytest.fixture
def files(tmp_path, monkeypatch):
    master_src = tmp_path / "Master.typ"
    master_src.write_text("master")
    master_pdf = tmp_path / "master.pdf"
    master_pdf.write_bytes(b"%PDF-master")
    (tmp_path / "resumes").mkdir()
    monkeypatch.setattr(apply, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "resume_source", lambda: master_src)
    monkeypatch.setattr(apply, "master_pdf", lambda log=print: master_pdf)
    monkeypatch.setattr(contract, "check", lambda path: [])
    return tmp_path, master_src


def tailored(tmp_path, age=0):
    path = tmp_path / "resumes" / "acme-senior-engineer.pdf"
    path.write_bytes(b"%PDF-tailored")
    stamp = time.time() + age
    os.utime(path, (stamp, stamp))
    return path


def attach(tmp_path, tailor=None, facts=FACTS):
    target, kind = apply.resume_for(JOB, facts, tmp_path / "out", log=lambda m: None, tailor=tailor)
    return target.read_bytes(), kind, target.name


def test_a_fresh_tailored_resume_is_used_under_a_professional_name(files):
    tmp_path, _ = files
    tailored(tmp_path, age=+60)
    content, kind, name = attach(tmp_path)
    assert (content, kind, name) == (b"%PDF-tailored", "tailored", "Testa_Person_Resume.pdf")


def test_a_tailored_resume_older_than_the_master_is_never_sent(files):
    tmp_path, _ = files
    tailored(tmp_path, age=-3600)
    content, kind, _ = attach(tmp_path)
    assert (content, kind) == (b"%PDF-master", "master")


def test_a_tailored_resume_failing_the_pdf_contract_is_never_sent(files, monkeypatch):
    tmp_path, _ = files
    tailored(tmp_path, age=+60)
    monkeypatch.setattr(contract, "check", lambda path: ["footer text leaked"] if "resumes" in str(path) else [])
    assert attach(tmp_path)[1] == "master"


def test_missing_tailored_resume_is_made_now_when_possible(files):
    tmp_path, _ = files
    made = []

    def tailor(job):
        made.append(job["title"])
        tailored(tmp_path, age=+60)
        return True

    content, kind, _ = attach(tmp_path, tailor=tailor)
    assert made == ["Senior Engineer"] and (content, kind) == (b"%PDF-tailored", "tailored now")


def test_when_tailoring_fails_the_master_goes_out(files):
    tmp_path, _ = files
    assert attach(tmp_path, tailor=lambda job: False)[1] == "master"


def test_tailored_only_policy_holds_the_application(files):
    tmp_path, _ = files
    facts = {**FACTS, "policy": {"resume": "tailored_only"}}
    with pytest.raises(apply.NeedsTailoring):
        attach(tmp_path, tailor=lambda job: False, facts=facts)


def test_tailoring_stops_for_the_run_after_a_credit_error(monkeypatch):
    from pilot import resume, scorer
    calls = []

    def doomed(*args, **kwargs):
        calls.append(1)
        raise RuntimeError("Error code: 400 - Your credit balance is too low to access the Anthropic API")

    monkeypatch.setattr(scorer, "build_client", lambda: (object(), "m"))
    monkeypatch.setattr(resume, "load", lambda path: {})
    monkeypatch.setattr(cli, "tailor_one", doomed)
    tailor = apply.make_tailorer(log=lambda m: None)
    assert tailor(JOB) is False and tailor(JOB) is False and tailor(JOB) is False
    assert len(calls) == 1 and "credit balance" in tailor.unavailable()
