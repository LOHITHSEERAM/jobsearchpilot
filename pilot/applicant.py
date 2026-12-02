"""The candidate's own facts, exactly as they get typed into application forms.

Everything here comes from `applicant.yaml` (gitignored) and every value in that
file was either supplied by the candidate or read off his resume. Nothing in
this module guesses: a fact that is missing stays missing, and the form planner
turns a missing fact behind a *required* question into a parked application
rather than an invented answer. An application cannot be recalled once it lands
in an employer's ATS, so "blank and parked" is always the cheaper mistake.

The file is plain YAML so it can be read and corrected by hand. `pilot
applicant` prints what is on file with the personal values redacted.
"""
import functools
import re
from datetime import timedelta
from pathlib import Path

import yaml

from . import db

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / "applicant.yaml"
EXAMPLE = ROOT / "applicant.example.yaml"

REQUIRED = (
    ("identity", "first_name"),
    ("identity", "last_name"),
    ("identity", "email"),
    ("identity", "phone"),
)

DEFAULT_POLICY = {
    "mode": "auto",            # auto: by score; approved: only jobs marked approved
    "min_score": 80,
    "daily_cap": 10,
    "per_company_days": 30,
    "write_free_text": True,   # model-written answers, checked against the resume
    "tick_required_consents": True,
    "resume": "tailored_or_master",  # or tailored_only: hold until a tailored resume exists
    "submit": False,           # the master switch; `pilot apply --submit` also needed
}


class ApplicantError(ValueError):
    pass


def _get(data, section, key):
    return (data.get(section) or {}).get(key)


def load(path=None):
    """Read and validate applicant.yaml. Raises ApplicantError with a readable
    message BEFORE any browser opens - discovering a bad file three forms into
    a run wastes the run."""
    path = Path(path or PATH)
    if not path.exists():
        raise ApplicantError(
            f"{path.name} not found. Copy {EXAMPLE.name} to {path.name} and fill it in.")
    data = yaml.safe_load(path.read_text()) or {}
    missing = [f"{s}.{k}" for s, k in REQUIRED if not _get(data, s, k)]
    if missing:
        raise ApplicantError(f"{path.name} is missing: {', '.join(missing)}")
    email = _get(data, "identity", "email")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-z]{2,}", email, re.I):
        raise ApplicantError(f"{path.name}: identity.email does not look like an email")
    skills = (data.get("work") or {}).get("skill_years")
    if skills is not None:
        if not isinstance(skills, dict):
            raise ApplicantError(f"{path.name}: work.skill_years must map a skill to its years")
        for skill, years in skills.items():
            if isinstance(years, bool) or not isinstance(years, (int, float)) or years < 0:
                raise ApplicantError(f"{path.name}: work.skill_years.{skill} must be a number of years")
    for i, entry in enumerate(data.get("answers") or []):
        if not isinstance(entry, dict) or not entry.get("question") or entry.get("answer") in (None, ""):
            raise ApplicantError(f"{path.name}: answers[{i}] needs both question and answer")
        try:
            re.compile(entry["question"])
        except re.error as error:
            raise ApplicantError(f"{path.name}: answers[{i}].question is not a valid pattern: {error}")
    data["policy"] = {**DEFAULT_POLICY, **(data.get("policy") or {})}
    return data


@functools.lru_cache(maxsize=1)
def settings():
    """applicant.yaml for the job search (filter, site searches, scoring), read
    once per process, or {} when there is none. `pilot` refuses to run the
    search without it (cli.check_setup), so {} only reaches library callers."""
    try:
        return load()
    except Exception:
        return {}


def search_gaps(facts):
    """What the job search needs from applicant.yaml that is not there."""
    gaps = []
    if not accepted_cities(facts):
        gaps.append("location.accepted_cities")
    if total_years(facts) is None:
        gaps.append("work.total_years")
    return gaps


def total_years(facts):
    """Whole years of experience on file, or None. Sets the over-spec cap, the
    seniority floor and the scorer's years ceiling."""
    years = _get(facts, "work", "total_years")
    if isinstance(years, bool) or not isinstance(years, (int, float)):
        return None
    return int(years)


# The same city under the other names postings use for it, so "BLR" or
# "Gurgaon" counts whichever spelling applicant.yaml lists.
CITY_ALIASES = (
    ("bengaluru", "bangalore", "blr"),
    ("hyderabad", "secunderabad", "hyd"),
    ("gurugram", "gurgaon"),
    ("mumbai", "bombay"),
    ("chennai", "madras"),
    ("kolkata", "calcutta"),
)


def _names(city):
    """Every name of a city, lowercased: ("bengaluru", "bangalore", "blr")."""
    city = str(city or "").strip().lower()
    return next((group for group in CITY_ALIASES if city in group), (city,))


def _listed(facts):
    return [str(c).strip() for c in (facts.get("location") or {}).get("accepted_cities") or []
            if str(c).strip()]


def accepted_cities(facts):
    """location.accepted_cities, lowercased, plus the other names of each city."""
    out = [city.lower() for city in _listed(facts)]
    for city in _listed(facts):
        out += _names(city)
    return list(dict.fromkeys(out))


def search_cities(facts):
    """Each accepted city once, as applicant.yaml spells it: the cities to search."""
    out = {}
    for city in _listed(facts):
        out.setdefault(_names(city), city)
    return list(out.values())


def search_places(facts):
    """Each search city as a place a job board geocodes: the full address for the
    home city ("Bengaluru, Karnataka, India"), "<city>, India" for the others."""
    home = _names((facts.get("address") or {}).get("city"))
    return [city_text(facts) if _names(city) == home else f"{city}, India"
            for city in search_cities(facts)]


# Titles to search LinkedIn and Naukri for when applicant.yaml names none.
DEFAULT_KEYWORDS = ("Senior Software Engineer", "Senior Backend Engineer",
                    "Backend Developer", "Platform Engineer")


def search_keywords(facts):
    keywords = [str(k).strip() for k in (facts.get("search") or {}).get("keywords") or []]
    return [k for k in keywords if k] or list(DEFAULT_KEYWORDS)


def preferences(facts):
    """What the candidate is looking for, in their words, for the scorer."""
    return str(facts.get("preferences") or "").strip()


def full_name(facts):
    ident = facts["identity"]
    return f'{ident["first_name"]} {ident["last_name"]}'


def phone_parts(facts):
    """(+91, 9xxxxxxxxx, '+91 9xxxxxxxxx') from whatever format is on file."""
    raw = str(facts["identity"]["phone"])
    digits = re.sub(r"\D", "", raw)
    code = str((facts.get("identity") or {}).get("phone_country_code") or "+91")
    code_digits = code.lstrip("+")
    national = digits[len(code_digits):] if raw.strip().startswith("+") and \
        digits.startswith(code_digits) else digits
    return code, national, f"{code} {national}"


def notice_days(facts):
    return int(_get(facts, "work", "notice_period_days") or 0)


def notice_text(facts):
    days = notice_days(facts)
    return "Immediate" if days == 0 else f"{days} days"


def start_date(facts, today=None):
    return (today or db.today()) + timedelta(days=notice_days(facts))


def lpa(value):
    """43 -> '43 LPA'; 45.5 -> '45.5 LPA'."""
    number = float(value)
    return f"{int(number) if number.is_integer() else number} LPA"


def current_ctc_lpa(facts):
    return _get(facts, "compensation", "current_lpa")


def expected_ctc_range(facts):
    low = _get(facts, "compensation", "expected_lpa_min")
    high = _get(facts, "compensation", "expected_lpa_max") or low
    return low, high


def expected_ctc_text(facts):
    low, high = expected_ctc_range(facts)
    if low is None:
        return None
    if high is None or float(high) == float(low):
        return lpa(low)
    return f"{lpa(low).replace(' LPA', '')}-{lpa(high)}"


def address_text(facts):
    addr = facts.get("address") or {}
    parts = [addr.get("line1"), addr.get("line2"), addr.get("city"),
             addr.get("state"), addr.get("postal_code"), addr.get("country")]
    return ", ".join(str(p) for p in parts if p)


def city_text(facts):
    addr = facts.get("address") or {}
    parts = [addr.get("city"), addr.get("state"), addr.get("country")]
    return ", ".join(str(p) for p in parts if p)


# ---------------------------------------------------------------------------
# Bootstrapping from the resume header. Used once by `pilot applicant init` so
# contact details are copied, never retyped.

EMAIL_RE = re.compile(r"\[([^\]\s]+\\?@[^\]\s]+)\]")
PHONE_RE = re.compile(r"\[(\+\d[\d\- ]{7,})\]")
LINKEDIN_RE = re.compile(r'link\("(https://(?:www\.)?linkedin\.com/in/[^"]+)"\)')
LOCATION_RE = re.compile(r"\[([A-Z][A-Za-z ]+, [A-Z][A-Za-z ]+)\]\s*\+\s*dot")


def contact_from_resume(source_text):
    out = {}
    email = EMAIL_RE.search(source_text)
    if email:
        out["email"] = email.group(1).replace("\\@", "@")
    phone = PHONE_RE.search(source_text)
    if phone:
        out["phone"] = phone.group(1).strip()
    linkedin = LINKEDIN_RE.search(source_text)
    if linkedin:
        out["linkedin"] = linkedin.group(1)
    location = LOCATION_RE.search(source_text)
    if location:
        out["location"] = location.group(1)
    return out


def redacted(facts):
    """A printable view: structure and coverage without the personal values."""
    lines = []
    for section, values in facts.items():
        if not isinstance(values, dict):
            continue
        lines.append(f"{section}:")
        for key, value in values.items():
            if section in ("identity", "address") and key not in ("phone_country_code",):
                shown = "<set>" if value not in (None, "") else "<missing>"
            else:
                shown = value
            lines.append(f"  {key}: {shown}")
    return "\n".join(lines)
