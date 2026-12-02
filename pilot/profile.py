"""Build the scorer's candidate profile FROM the resume, not beside it.

Why this is derived rather than written
---------------------------------------
The profile used to be a hand-maintained prose block in `scorer.py`. By
2026-11-22 it had drifted badly from the resume it was supposed to describe:

  * it had no Kotak Mahindra Bank at all, still saying "Zeta, Aug 2024 to
    present", and still claimed he was "currently serving notice";
  * it filed Jeeves and the multi-region health system under Altimetrik/PayPal
    when the resume has both under Zeta, and filed the PayPal document-processing
    work under TCS;
  * it asserted things absent from the resume entirely - trace sampling cutting
    volume 80%, RAG cutting hallucinations 40%, capacity forecasting with
    Prophet, C++, UTCP.

Every one of those makes the scorer reason about a career the candidate cannot
evidence. Two copies of a career will always diverge, so there is now one copy.
Edit the resume; the profile follows.

Preferences (what the candidate WANTS, as opposed to what they have done) are
not derivable from a resume, so they are written by hand in applicant.yaml
under `preferences:`, next to the other facts about the same person.
"""

import re

from . import applicant, resume

JOB_HEADER_RE = re.compile(
    r'#job\("(?P<company>.+?)",\s*"(?P<title>.+?)",\s*'
    r'"(?P<dates>.+?)",\s*"(?P<location>.+?)"\)')
BOLD_RE = re.compile(r"\*(.+?)\*")
LINK_RE = re.compile(r'#link\("[^"]*"\)\[(.+?)\]')
TYPST_FN_RE = re.compile(r"#\w+(?:\.\w+)*\([^)]*\)")
MARKUP_RE = re.compile(r"#(?:text|section|grid|align|v|h)\b[^\[]*\[(.*?)\]", re.S)
NAME_RE = re.compile(r"text\(size:\s*2[0-9.]+pt[^)]*\)\[(.+?)\]")
# The masthead's contact block carries the city he actually lives in. Read it
# rather than hardcoding one: this module exists so the scorer and the resume
# cannot disagree, and a stale literal here is exactly that disagreement. It
# said "Hyderabad" for a week after the resume moved to Bangalore.
HOME_RE = re.compile(r"\[\s*([A-Z][A-Za-z .'-]{2,30},\s*India)\s*\]")


def plain(text):
    """Typst markup out, readable prose in."""
    text = LINK_RE.sub(r"\1", text or "")
    text = BOLD_RE.sub(r"\1", text)
    text = MARKUP_RE.sub(r"\1", text)
    text = TYPST_FN_RE.sub(" ", text)
    text = re.sub(r"[\[\]]", "", text)
    return re.sub(r"[ \t]+", " ", text).strip()


def candidate_name(doc):
    match = NAME_RE.search(doc.get("preamble") or "")
    return match.group(1).strip() if match else "the candidate"


def candidate_home(doc):
    """Where the candidate lives, per the resume masthead. 'India' if it cannot be read."""
    match = HOME_RE.search(doc.get("preamble") or "")
    return match.group(1).strip() if match else "India"


def _job_parts(header):
    match = JOB_HEADER_RE.search(header or "")
    return match.groupdict() if match else None


def from_resume(doc, preferences=""):
    lines = [
        "You are ranking job descriptions for one specific engineer. "
        "Here is the candidate's profile, generated directly from their current "
        "resume so the two can never disagree.",
        "",
        f"{candidate_name(doc)}. Based in {candidate_home(doc)}.",
        "",
        "SUMMARY",
        plain(doc.get("summary") or ""),
        "",
        "EXPERIENCE (most recent first)",
    ]

    for job in doc.get("jobs") or []:
        parts = _job_parts(job.get("header"))
        if parts:
            lines.append(f"- {parts['company']}, {parts['title']}, "
                         f"{parts['dates']}, {parts['location']}")
        else:
            lines.append(f"- {job.get('company', 'Unknown')}")
        for bullet in job.get("bullets") or []:
            lines.append(f"    {plain(bullet['text'])}")
        for project in job.get("projects") or []:
            about = f" ({project['desc']})" if project.get("desc") else ""
            lines.append(f"    {plain(project.get('name', ''))}{about}")
            for bullet in project.get("bullets") or []:
                lines.append(f"      {plain(bullet['text'])}")

    lines += ["", "SKILLS"]
    for group in doc.get("skills") or []:
        lines.append(f"{group['label']}: {', '.join(group['items'])}")

    tail = plain(doc.get("tail") or "")
    if tail:
        lines += ["", "EDUCATION AND PROJECTS", tail]

    if preferences and preferences.strip():
        lines += ["", "WHAT THE CANDIDATE IS LOOKING FOR", preferences.strip()]
    return "\n".join(lines) + "\n"


def load(path=None, preferences=None):
    """Read the master resume (PILOT_RESUME) and project it into a scoring
    profile, ending with the preferences written in applicant.yaml."""
    from .cli import resume_source

    if preferences is None:
        preferences = applicant.preferences(applicant.settings())
    return from_resume(resume.load(path or resume_source()), preferences)
