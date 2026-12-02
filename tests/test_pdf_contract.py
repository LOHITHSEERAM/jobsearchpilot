"""The PDF a parser reads must match the career the candidate actually had.

These tests compile real Typst and re-extract the result, so they need the
`typst` binary and `pypdf`. They skip rather than fail when either is absent.
"""

import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

from pilot import contract, fit, resume, roletypes, tailor

pytest.importorskip("pypdf")
pytestmark = pytest.mark.skipif(shutil.which("typst") is None,
                                reason="typst binary not installed")

# The LONG master: every bullet plus master-only notes. It is never sent; what
# goes out is a two-page cut of it (pilot/fit.py), so that is what most of
# these tests compile.
MASTER = "/Users/lohithseeram/Sai_Lohith_Seeram_Resume.typ"


def compile_typst(source_path, tmp_path):
    pdf = tmp_path / "out.pdf"
    result = subprocess.run(["typst", "compile", str(source_path), str(pdf)],
                            capture_output=True, text=True)
    assert result.returncode == 0, f"typst failed: {result.stderr}"
    return pdf


def master_doc():
    if not os.path.exists(MASTER):
        pytest.skip(f"master resume not found at {MASTER}")
    return resume.load(MASTER)


def compile_text(text, folder):
    source = folder / "resume.typ"
    source.write_text(text, encoding="utf-8")
    return compile_typst(source, folder)


@pytest.fixture(scope="module")
def master_pdf(tmp_path_factory):
    """The untailored resume apply attaches: the master cut to two pages."""
    text, _ = fit.cut(master_doc())
    return compile_text(text, tmp_path_factory.mktemp("cut"))


@pytest.fixture(scope="module")
def full_pdf(tmp_path_factory):
    """EVERY bullet of the master, set exactly as a sent resume sets it. A
    bullet wraps the same wherever a cut puts it (same width, same text), so a
    clean full view means every unrephrased cut extracts cleanly."""
    return compile_text(resume.render(master_doc(), whole=True),
                        tmp_path_factory.mktemp("full"))


def test_every_master_bullet_extracts_cleanly_wherever_a_cut_puts_it(full_pdf):
    violations = contract.check(full_pdf, contract.record(master_doc()), max_pages=None)
    assert violations == [], "\n".join(["full-view contract violations:"] + violations)


def test_no_wrapped_line_anywhere_in_the_master_looks_like_a_header(full_pdf):
    """keep_whole() moves every line break off a capitalised word, so the
    residue the contract caps at 3 is zero, not merely under the cap."""
    text, _ = contract.extract(full_pdf)
    headers, lookalikes = contract.header_shaped(contract._experience_block(text))
    assert lookalikes == []
    assert len(headers) == len(master_doc()["jobs"])


def test_the_master_itself_compiles_for_reading(tmp_path):
    master_doc()
    compile_typst(MASTER, tmp_path)


def test_no_note_reaches_anything_parsed_from_the_master():
    """Notes carry interview prep, including answers the candidate never gave
    as claims ("the expected rollout answer is strangler fig"). In the corpus,
    such a phrase would let a tailored rephrase pass the fabrication check."""
    doc = master_doc()
    raw = Path(MASTER).read_text(encoding="utf-8")
    titles = re.findall(r'#note\("((?:[^"\\]|\\.)*)"', raw)
    assert len(titles) > 20
    body = resume.render(doc, whole=True).split('#section("Professional Summary")', 1)[1]
    sent = body + tailor.corpus_of(doc)          # the preamble's comments name #note(
    assert "#note(" not in sent
    for title in titles:
        assert title not in sent
    for only_in_notes in ("strangler", "Redisson", "Debezium"):
        assert only_in_notes in raw and only_in_notes not in sent


def test_every_bullet_names_known_kinds_and_every_role_has_work_to_lead_with():
    bullets = resume.bullets(master_doc())
    for bullet in bullets:
        assert set(bullet["kinds"]) <= {*roletypes.KINDS, fit.SUMMARY}, bullet["text"][:60]
    for key in roletypes.ROLE_TYPES:
        kind, _ = roletypes.focus(key)
        assert sum(kind in b["kinds"] for b in bullets) >= 10, key


@pytest.mark.parametrize("key", list(roletypes.ROLE_TYPES))
def test_each_role_cut_fits_two_pages_and_keeps_its_mix(key, tmp_path):
    """The rule from 2026-12-01: an AI role means MORE AI work, not only AI
    work. Without a model ranking, the mix alone must still hold."""
    doc = master_doc()
    kind, share = roletypes.focus(key)
    text, keep = fit.cut(doc, focus=kind, share=share)
    assert contract.check(compile_text(text, tmp_path), contract.record(doc)) == []
    kept = [b for b in resume.bullets(doc) if b["id"] in keep]
    on = sum(kind in b["kinds"] for b in kept)
    assert 0.4 <= on / len(kept) <= 0.8, (on, len(kept))
    assert len(kept) - on >= 5, "the rest of the career fell off the page"
    assert len(kept) <= fit.MAX_BULLETS
    for company in ("Kotak", "Zeta", "PayPal", "Tata Consultancy"):
        assert company in text
    for job in doc["jobs"]:                   # Kotak: held three months on 2026-12-01
        cap = fit.job_cap(job)
        ids = {b["id"] for b in job["bullets"]} | \
              {b["id"] for p in job["projects"] for b in p["bullets"]}
        assert cap is None or len(ids & keep) <= cap, job["company"]


def test_master_resume_satisfies_the_contract(master_pdf):
    violations = contract.check(master_pdf, contract.record(master_doc()))
    assert violations == [], "\n".join(["PDF contract violations:"] + violations)


def test_parser_sees_one_entry_per_real_employer_not_sixteen(master_pdf):
    """The defect this whole module exists for.

    Undated project headers used to make a parser report 16 employers, each
    flagged 'start date missing'. Workday then demands a company on every
    phantom row before it will accept the application.
    """
    text, _ = contract.extract(master_pdf)
    block = contract._experience_block(text)
    headers = [l.strip() for l in block.splitlines()
               if l.strip() and not l.strip().startswith(contract.BULLET)
               and contract.EMPLOYER_RE.match(l.strip())]
    expected = len(master_doc()["jobs"])
    assert len(headers) == expected, \
        f"expected {expected} employer lines, got {len(headers)}: {headers}"
    for company in ("Kotak", "Zeta", "PayPal", "Tata Consultancy"):
        assert any(company in h for h in headers), f"{company} missing from {headers}"


def test_only_the_current_role_is_open_ended(master_pdf):
    """Two 'Present' end dates reads as concurrent employment, and inflates
    years-of-experience on any system that sums the parsed ranges."""
    text, _ = contract.extract(master_pdf)
    present = [l.strip() for l in contract._experience_block(text).splitlines()
               if (m := contract.EMPLOYER_RE.match(l.strip()))
               and m.group("dates").endswith("Present")]
    assert len(present) == 1, f"expected exactly one current role, got: {present}"


def test_every_employer_line_carries_its_own_date_range(master_pdf):
    """Years of experience is computed from these parsed dates on major systems.

    A date in its own right-aligned grid cell becomes a separate extracted
    line, which both loses the date from the employer entry and adds a second
    header-shaped line per job.
    """
    text, _ = contract.extract(master_pdf)
    for line in contract._experience_block(text).splitlines():
        m = contract.EMPLOYER_RE.match(line.strip())
        if m:
            assert m.group("dates"), f"no date range on employer line: {line!r}"


def test_no_running_footer_leaks_into_the_body(master_pdf):
    """A footer is page content, so extraction splices it mid-sentence."""
    text, _ = contract.extract(master_pdf)
    assert not contract.PAGE_NUM_RE.search(text)


def test_bullets_survive_extraction_as_real_characters(master_pdf):
    """A drawn box() marker renders a pretty square and extracts as nothing,
    leaving a parser one run-on paragraph instead of separate achievements."""
    text, _ = contract.extract(master_pdf)
    assert text.count(contract.BULLET) >= 20


def test_no_em_dash_anywhere_in_body_text(master_pdf):
    text, _ = contract.extract(master_pdf)
    assert contract.EM_DASH not in text


# ---------------------------------------------------------------------------
# The checks must actually catch the defects, not just pass on a good file.
# ---------------------------------------------------------------------------

BROKEN_PREAMBLE = textwrap.dedent('''\
    #set page(paper: "us-letter", margin: 0.5in{footer})
    #set text(size: 9.5pt)
    #let section(title) = block(text(weight: "bold", upper(title)))
    #let job(company, title, dates, location) = {{
      grid(columns: (1fr, auto), align: (left, right), row-gutter: 3pt,
        text(weight: "bold", company), text(dates),
        text(style: "italic", title), text(location))
    }}
    #let proj(name) = block(text(weight: "bold", style: "italic", name))
    #set list(marker: {marker})
    #align(center)[#text(size: 19pt)[Sai Lohith Seeram]]
    ''')

BODY = textwrap.dedent('''\
    #section("Professional Summary")
    Senior Software Engineer with 7 years of experience.

    #section("Technical Skills")
    *Languages:* Java, Python

    #section("Work Experience")

    #job("Zeta", "Senior Software Engineer", "Aug 2024 - Present", "Hyderabad, India")

    {projects}

    #section("Education")
    Bachelor of Engineering | Gandhi Institute | 2019

    #section("Projects")
    - Arqly: a system-design learning platform.
    ''')


SYNTHETIC = ("Sai Lohith Seeram", 1)        # contract.record() of BODY below


def _write(tmp_path, footer="", marker="[•]", projects=""):
    tmp_path.mkdir(parents=True, exist_ok=True)
    src = tmp_path / "r.typ"
    src.write_text(BROKEN_PREAMBLE.format(footer=footer, marker=marker)
                   + BODY.format(projects=projects))
    return src


def test_catches_undated_project_headers(tmp_path):
    """The original defect: a standalone bold project name reads as an employer."""
    good = _write(tmp_path / "a", projects="- Built the thing that does the thing")
    bad = _write(tmp_path / "b", projects=(
        '#proj("FlowSense, a Service Mesh Observability Platform")\n'
        "- Built the thing that does the thing"))

    clean = contract.check(compile_typst(good, tmp_path / "a"), SYNTHETIC)
    dirty = contract.check(compile_typst(bad, tmp_path / "b"), SYNTHETIC)
    assert not any("header-shaped" in v for v in clean)
    assert any("header-shaped" in v or "employer lines" in v for v in dirty), \
        f"an undated #proj header went undetected; violations were {dirty}"


def test_catches_a_running_footer(tmp_path):
    src = _write(tmp_path / "f",
                 footer=', footer: context [#counter(page).display() / 2]',
                 projects="- Built the thing")
    violations = contract.check(compile_typst(src, tmp_path / "f"), SYNTHETIC)
    assert any("page-number" in v for v in violations)


def test_catches_a_drawn_bullet_marker_that_extracts_as_nothing(tmp_path):
    src = _write(tmp_path / "m", marker="box(width: 3pt, height: 3pt, fill: black)",
                 projects="- Built the thing")
    pdf = compile_typst(src, tmp_path / "m")
    text, _ = contract.extract(pdf)
    assert contract.BULLET not in text, \
        "expected a drawn marker to vanish from the extracted text"


def test_catches_a_tilde_read_as_a_non_breaking_space(tmp_path):
    """`~` is a non-breaking space in Typst markup. Writing "~10x" meaning
    "about 10x" silently drops the word and leaves a stray U+00A0."""
    src = _write(tmp_path / "t", projects="- Raised throughput ~10x in one quarter")
    violations = contract.check(compile_typst(src, tmp_path / "t"), SYNTHETIC)
    assert any("non-breaking space" in v for v in violations)


def test_the_master_has_no_stray_non_breaking_spaces(master_pdf):
    text, _ = contract.extract(master_pdf)
    assert " " not in text
