import re
from datetime import date, timedelta

CITY_RE = re.compile(r"\b(hyderabad|secunderabad|hyd|bengaluru|bangalore|blr)\b", re.I)
REMOTE_RE = re.compile(r"\bremote\b", re.I)
INDIA_RE = re.compile(r"\bindia\b", re.I)

ENGINEERING_RE = re.compile(
    r"\b(engineer|engineering|developer|programmer|sde|swe|sre|technologist)\b",
    re.I,
)
YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*(?:\+|\s*(?:to|-|–)\s*\d{1,2})?\s*\+?\s*(?:yrs?|years?)\b",
    re.I,
)
EXCLUDE_LEVEL_RE = re.compile(
    r"(\bintern\b|\binternship\b|\bjunior\b|\bjr\.?\b|\bassociate\b|\bfresher\b"
    r"|\btrainee\b|\bgraduate\b|\bentry[\s\-]level\b|\bsde[\s\-]?1\b"
    r"|\bswe[\s\-]?i\b|\bsoftware engineer[\s\-]?i\b"
    r"|\bmanager\b|\bdirector\b|\bvp\b|\bvice president\b|\bhead of\b"
    r"|\bchief\b|\barchitect\b)",
    re.I,
)
EXCLUDE_FUNCTION_RE = re.compile(
    r"(\bfront[\s\-]?end\b|\bui engineer\b|\breact\b|\bangular\b|\bvue\b"
    r"|\bandroid\b|\bios\b|\bmobile\b|\bflutter\b"
    r"|\bqa\b|\bsdet\b|\btest engineer\b|\bautomation engineer\b"
    r"|\bdata analyst\b|\bbusiness analyst\b|\bsupport engineer\b"
    r"|\bsolutions? engineer\b|\bsales engineer\b|\bpresales\b"
    r"|\bdeveloper advocate\b|\bdevrel\b|\btechnical writer\b|\bdesigner\b)",
    re.I,
)

SERVICE_COMPANIES = {
    "tcs", "tata consultancy", "infosys", "wipro", "cognizant", "accenture",
    "capgemini", "hcl", "hcltech", "tech mahindra", "lti", "ltimindtree",
    "mindtree", "mphasis", "yash", "cgi", "virtusa", "ust", "ust global",
    "persistent", "hexaware", "zensar", "birlasoft", "coforge", "nagarro",
    "happiest minds", "sonata", "cybage", "quest global", "igate", "syntel",
    "randstad", "adecco", "collabera", "insight global", "robert half",
    "michael page", "abc consultants", "teamlease", "quess",
    "wissen", "neosoft", "mobile programming", "kickdrum", "resultant",
    "gspann", "damco", "iris software", "brillio", "incedo", "xebia",
    "globallogic", "luxoft", "epam", "thoughtworks", "infogain",
}

COMPANY_SUFFIXES = re.compile(
    r"\b(private|pvt|limited|ltd|inc|incorporated|llc|llp|corporation|corp|"
    r"technologies|technology|solutions|labs|india)\b",
    re.I,
)


def normalize_title(title):
    text = re.sub(r"\(.*?\)|\[.*?\]", " ", title or "")
    text = re.sub(r"\b(req|job|id)[\s\-#]*\d+\b", " ", text, flags=re.I)
    text = re.sub(r"[^a-z0-9\s]", " ", text.lower())
    return re.sub(r"\s+", " ", text).strip()


def normalize_company(name):
    text = re.sub(r"[^a-z0-9\s]", " ", (name or "").lower())
    text = COMPANY_SUFFIXES.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()


def location_ok(location):
    if not location:
        return False
    if CITY_RE.search(location):
        return True
    return bool(REMOTE_RE.search(location) and INDIA_RE.search(location))


def years_lower_bound(title):
    match = YEARS_RE.search(title or "")
    return int(match.group(1)) if match else None


def seniority_ok(title):
    if EXCLUDE_LEVEL_RE.search(title or ""):
        return False
    low = years_lower_bound(title)
    return low is None or low >= 4


def function_ok(title):
    if EXCLUDE_FUNCTION_RE.search(title or ""):
        return False
    return bool(ENGINEERING_RE.search(title or ""))


def company_ok(company):
    normalized = normalize_company(company)
    if not normalized:
        return False
    words = normalized.split()
    for blocked in SERVICE_COMPANIES:
        if normalized == blocked or normalized.startswith(blocked + " "):
            return False
        if " " not in blocked and blocked in words:
            return False
    return True


def is_fresh(posted_at, today, max_age_days=21):
    if not posted_at:
        return True
    try:
        posted = date.fromisoformat(posted_at[:10])
    except ValueError:
        return True
    return posted >= today - timedelta(days=max_age_days)


RULES = [
    ("location", lambda j, today: location_ok(j.location)),
    ("seniority", lambda j, today: seniority_ok(j.title)),
    ("function", lambda j, today: function_ok(j.title)),
    ("company", lambda j, today: company_ok(j.company)),
    ("stale", lambda j, today: is_fresh(j.posted_at, today)),
]


def apply_rules(jobs, today):
    survivors = []
    rejections = []
    for job in _dedupe(jobs):
        reason = next((name for name, rule in RULES if not rule(job, today)), None)
        if reason:
            rejections.append((job, reason))
        else:
            survivors.append(job)
    return survivors, rejections


def _dedupe(jobs):
    best = {}
    for job in jobs:
        key = (normalize_company(job.company), normalize_title(job.title))
        current = best.get(key)
        if current is None or (job.posted_at or "") > (current.posted_at or ""):
            best[key] = job
    return list(best.values())
