"""Acceptance checks run against the EXTRACTED TEXT of a generated resume PDF.

Why this module exists
----------------------
Everything a screening system sees is the extracted text stream, not the page.
A resume can look immaculate and still extract as something else entirely. On
2026-11-22 this exact file rendered beautifully and extracted as SIXTEEN
employers for a three-employer career, because six undated project headers and
three role/location rows sat in positions a parser reads as job entries.

So these checks never look at the rendered page. They re-extract the PDF and
assert on the text a parser would actually consume.

What is deliberately NOT checked
--------------------------------
No composite "ATS score", no word count, no action-verb-opener count. Those are
not real: one identical resume scores 9 / 23 / 27 / 40 / 42 across five public
checkers, and keyword-stuffing (including hidden white text) moved two of them
to 80 and 95. Across 37,212 bullet openers, 18 of the top 20 verbs on
interviewed resumes also appear in the top 20 on non-interviewed ones. Gating
on any of that makes the resume worse, not better.

Gate on the extracted RECORD. Log the rest or ignore it.
"""

import re
import unicodedata

# The expected employer lines are the master's #job entries, counted from the
# Typst source (record() below), never from the PDF. Any other header-shaped
# line inside WORK EXPERIENCE is a phantom entry that a parser will ask the
# candidate to date by hand: a count above the master's IS the 16-employer
# defect returning.

# A continuation line of a wrapped bullet that happens to begin with a capital
# or an open paren is weakly header-shaped. These are far lower risk than a
# standalone bold line, but they are the residual of the 16-employer defect, so
# they are capped rather than ignored: the number may fall, never rise. Drive it
# to zero by rewording the bullet so the wrap lands on a lowercase word.
MAX_WRAP_LOOKALIKES = 3

SECTIONS = ["PROFESSIONAL SUMMARY", "TECHNICAL SKILLS", "WORK EXPERIENCE",
            "EDUCATION", "PROJECTS"]

BULLET = "•"
ALLOWED_NON_ASCII = {"•", "·", "’"}  # bullet, middot, curly apostrophe

# Present in ~92% of machine-written resumes at about four per document, which
# makes it the single strongest surface tell of LLM prose to a human screener.
EM_DASH = "—"

# Vendor-neutral register words that read as generated. If the posting itself
# uses the exact phrase it may appear once, so this is reported, not fatal.
AI_REGISTER = ["utilize", "leverage", "spearhead", "foster", "streamline",
               "seamless", "robust", "results-driven", "proven track record",
               "detail-oriented"]

# An instruction aimed at an AI reader. Detected in production at ~98% recall
# and surfaced to humans as concealment. Must never appear, including by
# accident from a template or a pasted job description.
INJECTION = ["ignore previous", "ignore all previous", "as an ai",
             "rate this candidate", "exceptionally qualified",
             "highly recommend this candidate", "system prompt"]

EMPLOYER_RE = re.compile(r"^(?P<co>[^|]+)\|(?P<title>[^|]+)\|\s*"
                         r"(?P<dates>[A-Z][a-z]{2}\s+\d{4}\s-\s(?:[A-Z][a-z]{2}\s+\d{4}|Present))"
                         r"\s*\|(?P<loc>[^|]+)$")
PAGE_NUM_RE = re.compile(r"\d+\s*/\s*\d+")
FANCY_DASH_RE = re.compile(r"[‐-―−]\s*\d{4}|\d{4}\s*[‐-―−]")
ZERO_WIDTH_RE = re.compile(r"[​‌‍﻿]")
LIGATURE_RE = re.compile(r"[ﬀ-ﬆ]")


def extract(pdf_path):
    """Return (text, n_pages). Raises ImportError if pypdf is unavailable."""
    from pypdf import PdfReader

    reader = PdfReader(str(pdf_path))
    pages = [p.extract_text() or "" for p in reader.pages]
    return "\n".join(pages), len(pages)


def _experience_block(text):
    if "WORK EXPERIENCE" not in text:
        return ""
    rest = text.split("WORK EXPERIENCE", 1)[1]
    for closer in ("EDUCATION", "PROJECTS"):
        if closer in rest:
            rest = rest.split(closer, 1)[0]
    return rest


def header_shaped(block):
    """(employer lines, other header-shaped lines) in a WORK EXPERIENCE block."""
    headers, wrap_lookalikes = [], []
    for line in block.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(BULLET):
            continue
        if not re.match(r"^[A-Z(]", stripped):
            continue
        (headers if EMPLOYER_RE.match(stripped) else wrap_lookalikes).append(stripped)
    return headers, wrap_lookalikes


def record(doc):
    """(name, employers) a parser must read off any PDF made from this resume:
    the masthead name, and one employer line per #job entry."""
    from .profile import candidate_name
    return candidate_name(doc), len(doc["jobs"])


def master_record():
    """record() of the master resume (PILOT_RESUME)."""
    from . import resume
    from .cli import resume_source
    return record(resume.load(resume_source()))


def check(pdf_path, expected=None, max_pages=2):
    """Return a list of violation strings. Empty list means the PDF is shippable.

    `expected` is record() of the resume the PDF was made from, by default the
    master's. `max_pages=None` checks everything except length: the tests use it
    on the master rendered in full (every bullet), which is never sent but
    proves each bullet extracts cleanly wherever a cut happens to place it."""
    expected_name, expected_employers = expected or master_record()
    text, n_pages = extract(pdf_path)
    bad = []

    # --- the record a parser builds -------------------------------------
    block = _experience_block(text)
    if not block:
        return ["WORK EXPERIENCE section not found in extracted text"]

    headers, wrap_lookalikes = header_shaped(block)

    if len(headers) != expected_employers:
        bad.append(f"expected {expected_employers} employer lines in WORK EXPERIENCE, "
                   f"found {len(headers)}: {headers}")
    if len(wrap_lookalikes) > MAX_WRAP_LOOKALIKES:
        bad.append(f"{len(wrap_lookalikes)} header-shaped non-employer lines in WORK "
                   f"EXPERIENCE (cap {MAX_WRAP_LOOKALIKES}). A parser may read these as "
                   f"undated jobs: {wrap_lookalikes}")

    # Company, title, dates and location must survive as ONE line. If the date
    # lives in its own right-aligned grid cell it becomes a second header-shaped
    # line per job, and years-of-experience is computed from these parsed dates.
    for h in headers:
        m = EMPLOYER_RE.match(h)
        if not m:
            continue
        if not m.group("co").strip():
            bad.append(f"employer line has an empty company field: {h!r}")
        if not m.group("loc").strip():
            bad.append(f"employer line has an empty location field: {h!r}")

    # --- sections -------------------------------------------------------
    for name in SECTIONS:
        if name not in text:
            bad.append(f"section heading {name!r} not found in extracted text")
        elif text.count(name) > 1:
            bad.append(f"section heading {name!r} appears {text.count(name)} times")
    if "EDUCATION" in text and "PROJECTS" in text:
        if text.index("EDUCATION") > text.index("PROJECTS"):
            bad.append("PROJECTS precedes EDUCATION; Education must close the "
                       "experience section before any project content appears")

    # --- contact --------------------------------------------------------
    if text.count(expected_name) != 1:
        bad.append(f"name appears {text.count(expected_name)} times, expected exactly 1")
    if "@" not in text:
        bad.append("no email address found in extracted text")

    # --- running header/footer -------------------------------------------
    # A footer is drawn into the page content stream, so extraction splices it
    # INTO the body. A previous revision injected "... 1 / 2" between two bullets.
    if PAGE_NUM_RE.search(text):
        bad.append(f"page-number text leaked into the body: "
                   f"{PAGE_NUM_RE.search(text).group(0)!r}")

    # --- token integrity --------------------------------------------------
    if LIGATURE_RE.search(text):
        bad.append("ligature glyphs present; a literal search for 'staff' or "
                   "'workflow' will miss")
    if ZERO_WIDTH_RE.search(text):
        bad.append("zero-width characters present")
    if " " in text:
        # `~` is a NON-BREAKING SPACE in Typst markup, not a tilde. Writing
        # "~10x" meaning "about 10x" silently renders as "\xa010x": the word
        # "approximately" disappears and a stray U+00A0 lands in the document.
        # Caught on the real resume 2026-11-23. Write "roughly" instead.
        bad.append("non-breaking space (U+00A0) in the text, usually a literal "
                   "`~` in the Typst source being read as a space")
    if FANCY_DASH_RE.search(text):
        bad.append(f"non-ASCII dash adjacent to a year: "
                   f"{FANCY_DASH_RE.search(text).group(0)!r}")
    for word in re.findall(r"\b\w+-\s+\w+\b", text):
        if "- " in word:
            bad.append(f"hyphen-split token across a line break: {word!r}")
            break
    stray = {c for c in text if ord(c) > 127} - ALLOWED_NON_ASCII
    stray = {c for c in stray if not unicodedata.category(c).startswith("Z")}
    if stray:
        bad.append(f"unexpected non-ASCII characters: "
                   f"{sorted((c, hex(ord(c))) for c in stray)}")

    # --- things that must never ship --------------------------------------
    if EM_DASH in text:
        bad.append(f"em dash present ({text.count(EM_DASH)}x) in body text")
    low = text.lower()
    for phrase in INJECTION:
        if phrase in low:
            bad.append(f"text addressed to an AI reader: {phrase!r}")

    if max_pages and n_pages > max_pages:
        bad.append(f"{n_pages} pages, maximum is {max_pages}")
    if not text.strip():
        bad.append("no text layer: the PDF extracts as zero characters")

    return bad


def advisory(pdf_path):
    """Non-gating observations. Logged for history, never a build failure."""
    text, n_pages = extract(pdf_path)
    low = text.lower()
    return {
        "pages": n_pages,
        "words": len(text.split()),
        "bullets": text.count(BULLET),
        "ai_register_hits": [w for w in AI_REGISTER if w in low],
    }
