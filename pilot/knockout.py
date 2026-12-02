"""Decide whether an application is answerable BEFORE spending a resume on it.

Why this runs first
-------------------
The knockout question is the only documented automatic rejection anywhere in the
modern stack. Greenhouse's Auto-reject fires on yes/no and select custom
questions and never reads the resume; Ashby's global auto-reject works the same
way; Workable confirms knockout failures cost zero AI credits because they fire
before screening runs. Meanwhile Greenhouse states its Talent Matching "does not
auto-reject or auto-advance any candidate" and Ashby's AI "never ranks or gives
numerical ratings".

So a rejection almost never comes from the resume being badly formatted. It comes
from a form answer, usually about work authorisation. Of 2,718 US engineering
roles sampled, 90.7% of forms asked about sponsorship and it was required on
99.2% of those - while 88.1% of the posting TEXT said nothing about it. You
cannot tell from the job description. You have to read the form.

What each source can actually tell us
-------------------------------------
Measured against the live APIs on 2026-11-22:
  Greenhouse  per-job `?questions=true` returns the full application form, with
              `required` flags and field types. Real knockout detection.
  Lever       posting API exposes `country` and `workplaceType`. No form.
  Ashby       job board API exposes `isRemote`, `workplaceType`, `location` and
              `secondaryLocations`. No form.
For Lever and Ashby this degrades to structural signals plus a JD-text scan, and
says UNKNOWN rather than pretending. Never report a verdict the data cannot support.
"""

import re

ANSWERABLE = "answerable"
HARD_NO = "hard_no"
UNKNOWN = "unknown"

# Country-locked eligibility. These are disqualifying for a candidate living in
# India no matter how good the resume is.
AUTH_WALL_RE = re.compile(
    r"(must be (?:legally )?(?:authori[sz]ed|eligible) to work in the (?:us|u\.s\.|united states|uk|united kingdom|eu)"
    r"|(?:we|company) (?:do|does) not (?:offer|provide) (?:visa )?sponsorship"
    r"|no visa sponsorship|without sponsorship|unable to sponsor"
    r"|requires? (?:us|u\.s\.) citizenship|must be a (?:us|u\.s\.) citizen"
    r"|security clearance|public trust clearance|ts/sci"
    r"|green card holder|permanent resident of the united states)",
    re.I,
)

# "Remote" that silently means "remote within one country we are not in".
# Only 0.2% of 15,860 remote US postings stated they sponsor, and software roles
# restrict MORE often than other functions.
US_LOCKED_REMOTE_RE = re.compile(
    r"(remote\s*[\(\-,]\s*(?:us|u\.s\.|usa|united states)\b"
    r"|us[\s\-]based (?:only|candidates)|within the (?:united states|us)\b"
    r"|(?:us|u\.s\.|usa|canada|uk|emea|latam)[\s\-]only\b"
    r"|must (?:reside|be located) in the (?:us|united states|uk)\b)",
    re.I,
)

# Positive eligibility for someone living in India.
INDIA_OK_RE = re.compile(
    r"(remote\s*[\(\-,]?\s*india\b|\bindia\b|\bapac\b|south asia"
    r"|remote\s*[\(\-,]?\s*(?:worldwide|global|anywhere)"
    r"|work from anywhere|employer of record|\beor\b"
    r"|independent contractor|contractor of record)",
    re.I,
)

CITY_RE = re.compile(
    r"\b(hyderabad|secunderabad|bengaluru|bangalore|chennai|pune|mumbai|"
    r"delhi|gurgaon|gurugram|noida|kolkata)\b", re.I)

# Form questions whose WRONG answer ends the application immediately. Detected on
# the label, since the auto-reject rule is attached to the question not the text.
SPONSORSHIP_Q_RE = re.compile(
    r"(sponsorship|visa status|work authori[sz]ation|authori[sz]ed to work"
    r"|right to work|require.*sponsor|legally (?:authori[sz]ed|entitled) to work)",
    re.I,
)
LOCATION_Q_RE = re.compile(
    r"(are you (?:currently )?(?:located|based|residing)"
    r"|willing to relocate|current location|which (?:city|country))", re.I,
)
CLEARANCE_Q_RE = re.compile(r"(security clearance|citizenship status)", re.I)

# Required questions that need a prepared, consistent answer rather than an
# improvised one. In India these are hard search filters too, so the number he
# gives here should match the number in his portal profiles.
PREPARE_Q_RE = re.compile(
    r"(current ctc|expected ctc|current salary|expected salary|compensation"
    r"|notice period|when can you (?:join|start)|availability"
    r"|total years|years of experience|portfolio|github)", re.I,
)

# A postgraduate degree stated as mandatory.
#
# The first version of this was wrong in three ways and wrongly blocked 9 of the
# 10 hard_no verdicts in the first full run on 2026-11-23, including a Wells
# Fargo "Principal Engineer - GenAI & Agentic AI":
#
#   1. `m\.?s\.?` had no leading word boundary, so it matched the tail of
#      "systems.", "platforms.", "programs.". Bare "ms" is now gone entirely;
#      only the unambiguous dotted "M.S." form is matched.
#   2. `[^.]` matches newlines, so a stray "ms." could reach a "Required
#      Qualifications" heading two paragraphs later. Now `[^.\n]`, and
#      non-greedy, so the window is a single clause.
#   3. "Bachelor's or master's" is an ALTERNATIVE, not a wall - a bachelor's
#      satisfies it. Handled by BACHELOR_ALTERNATIVE_RE below.
DEGREE_WALL_RE = re.compile(
    # (?!\w) rather than \b: an abbreviation ending in a period ("M.S.",
    # "Ph.D.") has no word boundary after it, so \b silently never matched.
    r"\b(?:master'?s|ph\.?\s?d\.?|doctorate|m\.?\s?tech|m\.s\.)(?!\w)"
    r"(?:\s+degree)?[^.\n]{0,40}?\b(?:is\s+)?(?:required|mandatory)\b"
    r"|\brequire[sd]\b[^.\n]{0,30}?\b(?:master'?s|ph\.?\s?d\.?|doctorate)\b",
    re.I,
)

# "Bachelor's or master's in CS required" admits a bachelor's, so it is not a
# postgraduate wall. Checked against the text immediately before the match.
BACHELOR_ALTERNATIVE_RE = re.compile(
    r"\bbachelor'?s?\b[^.\n]{0,40}$|\bor\s+$", re.I)

YEARS_REQ_RE = re.compile(
    r"\b(\d{1,2})\s*\+?\s*(?:or more\s*)?(?:yrs?|years?)\b[^.]{0,40}"
    r"(?:required|experience|exp\b)", re.I,
)


def _postgraduate_wall(text):
    """The matched phrase if a postgraduate degree is genuinely mandatory.

    Returns None when a bachelor's is offered as an alternative, which is the
    common case and not a wall for this candidate.
    """
    for match in DEGREE_WALL_RE.finditer(text or ""):
        before = text[max(0, match.start() - 60):match.start()]
        if BACHELOR_ALTERNATIVE_RE.search(before):
            continue
        return match.group(0)
    return None


def _question_labels(questions):
    out = []
    for q in questions or []:
        label = (q.get("label") or "").strip()
        if label:
            out.append((label, bool(q.get("required")),
                        [f.get("type") for f in q.get("fields") or []]))
    return out


def classify(title="", location="", jd_text="", questions=None,
             structured=None, candidate_years=7):
    """Return a verdict dict for one posting.

    `structured` carries source-specific fields we trust more than prose:
    {"country": "IN", "workplace_type": "Remote", "is_remote": True}.
    `questions` is Greenhouse's parsed application form, when available.
    """
    text = " ".join(filter(None, [title, location, jd_text]))
    structured = structured or {}
    blockers, must_answer, notes = [], [], []

    # --- country-locked eligibility -------------------------------------
    auth = AUTH_WALL_RE.search(text)
    if auth:
        blockers.append(f"work-authorisation wall: {auth.group(0)[:70]!r}")

    in_india = bool(CITY_RE.search(location or "")
                    or re.search(r"\bindia\b", location or "", re.I)
                    or (structured.get("country") or "").upper() in {"IN", "INDIA"})

    if not in_india:
        us_locked = US_LOCKED_REMOTE_RE.search(text)
        if us_locked:
            blockers.append(f"country-locked remote: {us_locked.group(0)[:50]!r}")
        elif INDIA_OK_RE.search(text):
            notes.append("remote wording admits India / worldwide / EOR")
        else:
            notes.append("no India eligibility signal found; treat as unknown")

    # --- stated degree wall ----------------------------------------------
    degree = _postgraduate_wall(jd_text or "")
    if degree:
        blockers.append(f"degree gate: {degree[:60]!r}")

    # --- years threshold --------------------------------------------------
    for match in YEARS_REQ_RE.finditer(jd_text or ""):
        required = int(match.group(1))
        if required > candidate_years:
            notes.append(f"posting asks {required}y vs {candidate_years}y")
            break

    # --- the actual form --------------------------------------------------
    labels = _question_labels(questions)
    if labels:
        for label, required, _types in labels:
            if SPONSORSHIP_Q_RE.search(label):
                (blockers if (required and not in_india) else must_answer).append(
                    f"sponsorship question{' (required)' if required else ''}: {label[:80]}")
            elif CLEARANCE_Q_RE.search(label):
                blockers.append(f"clearance/citizenship question: {label[:80]}")
            elif LOCATION_Q_RE.search(label) and required:
                must_answer.append(f"location question: {label[:80]}")
            elif PREPARE_Q_RE.search(label) and required:
                must_answer.append(f"needs a prepared answer: {label[:80]}")

    # --- verdict -----------------------------------------------------------
    if blockers:
        verdict = HARD_NO
    elif labels:
        # We read the real form and found no wall.
        verdict = ANSWERABLE
    elif in_india:
        # No form available, but the role is physically in India.
        verdict = ANSWERABLE
    else:
        verdict = UNKNOWN

    return {
        "verdict": verdict,
        "blockers": blockers,
        "must_answer": must_answer,
        "notes": notes,
        "questions_seen": len(labels),
        "form_was_read": bool(labels),
    }


def should_tailor(verdict_dict):
    """Never spend a tailored resume on a posting that cannot be submitted."""
    return verdict_dict["verdict"] != HARD_NO
