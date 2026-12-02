import os
import re
from datetime import date, timedelta

from . import applicant, knockout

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
    r"|\btrainee\b|\bgraduate\b|\bentry[\s\-]level\b|\bsde[\s\-]?[1i]\b"
    # Level I / 1 under any engineer title: "Software Dev Engineer I" (Amazon),
    # "Platform Engineer 1". "Engineer II", "Engineer 10" and "Engineer In Test" stay.
    r"|\bswe[\s\-]?i\b|\bengineer[\s\-]+[1i]\b"
    r"|\bmanager\b|\bdirector\b|\bvp\b|\bvice president\b|\bhead of\b"
    r"|\bchief\b|\barchitect\b)",
    re.I,
)
EXCLUDE_FUNCTION_RE = re.compile(
    r"(\bfront[\s\-]?end\b|\bui engineer\b|\breact\b|\bangular\b|\bvue\b"
    r"|\bandroid\b|\bios\b|\bmobile\b|\bflutter\b"
    r"|\bqa\b|\bsdet\b|\btest engineer\b|\bautomation engineer\b"
    r"|\bdata analyst\b|\bbusiness analyst\b|\bsupport engineer(ing)?\b"
    r"|\bsolutions? engineer\b|\bsales engineer\b|\bpresales\b"
    r"|\bdeveloper advocate\b|\bdevrel\b|\btechnical writer\b|\bdesigner\b"
    # DevOps-type roles: he wants backend or platform work, not ops (2026-11-27).
    # "Backend Infrastructure" and "Platform" titles stay in.
    r"|\bdev[\s\-]?(sec[\s\-]?)?ops\b|\bsre\b|\bsite reliability\b|\bmlops\b"
    r"|\bcloud (engineer|ops|operations)\b|\b(release|build)( and release)? engineer\b"
    r"|\bdeployment\b|\binfra(structure)? engineer|\b(sde|swe)[\s\-]?(\d|i{1,3})?[\s,\-]+infra(structure)?\s*$)",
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
    # Sai, 2026-11-27: "dont apply to service based or consulting companies".
    "deloitte", "pwc", "pricewaterhousecoopers", "kpmg", "ey", "ernst young", "mckinsey",
    "bcg", "boston consulting", "bain", "genpact", "concentrix", "teleperformance", "wns",
    "exl", "exlservice", "firstsource", "altimetrik", "sigmoid", "tiger analytics",
    "mu sigma", "latentview", "fractal", "fractal analytics", "tredence", "course5",
    "publicis sapient", "sapient", "globant", "ness digital", "ntt data", "dxc", "atos",
    "kyndryl", "unisys", "mastek", "sasken", "cyient", "ltts", "l t technology services",
    "tata elxsi", "kpit", "synechron", "sopra steria", "ciklum", "grid dynamics",
    "softserve", "endava", "valtech", "sedin", "ascendion", "movate", "photon", "kellton",
    "indium software", "ideas2it", "hashedin", "impetus", "capco", "jade global",
    "accolite", "bounteous", "mindsprint", "3i infotech", "pylon management consulting",
    "talent corner", "careernet", "xpheno", "ibm consulting", "nttdata", "hitachi consulting",
}
# A services firm not on the list usually says so in its name...
SERVICE_NAME_RE = re.compile(
    r"\b(infotech|infosystems?|it services|it solutions|software services|consultancy|"
    r"consulting|consultants?|staffing|manpower|recruitment|recruiters|hr services|"
    r"hr solutions|outsourcing|bpo|kpo)\b", re.I)
# ...or in how it describes itself. These read the company lines the portal sources
# write ("Industry:", "Company tagline:", "About the company:", "Posted by:"), and a
# few phrases a product company never uses about itself anywhere in a description.
# Naukri's "IT Services & Consulting" tag is NOT used: it also labels GitLab, Avaya
# and Allstate.
SERVICE_INDUSTRY_RE = re.compile(
    r"^industry:.*\b(recruitment|staffing|bpm|bpo|kpo|management consulting)\b", re.I | re.M)
ABOUT_LINE_RE = re.compile(r"^(company tagline|about the company|posted by):(.*)$", re.I | re.M)
# Says outright that it is a services business.
SERVICE_STRONG_RE = re.compile(
    r"\bconsult(ing|ancy) (firm|company)\b|\bconsultancy\b|\bit services\b|\bstaffing\b|"
    r"\brecruitment (agency|firm|consultant)|\boutsourcing\b|\bproduct engineering services\b|"
    r"\bprovides (software|it|technology|consulting|engineering) services\b", re.I)
# Sells services, unless the same line also describes a product it sells
# ("an end-to-end merchandising platform and consulting services").
SERVICE_WEAK_RE = re.compile(
    r"\b(technology|digital|software|engineering|data|analytics|ai) (services|consulting)\b|"
    r"\bconsulting services\b|\bservices to (enterprises|clients)\b|\bfor (our|its) clients\b",
    re.I)
PRODUCT_RE = re.compile(r"\b(platform|product|saas|software-as-a-service)\b", re.I)


def services_described(text):
    """A company line of a portal posting that says the employer sells services.
    A line that also names a product of its own ("an AI-native SaaS and consulting
    company") is a product company with a services arm, and passes; the product
    word must sit outside the services phrase ("product engineering services")."""
    for match in ABOUT_LINE_RE.finditer(text or ""):
        line = match.group(2)
        for pattern in (SERVICE_STRONG_RE, SERVICE_WEAK_RE):
            hit = pattern.search(line)
            if hit and not PRODUCT_RE.search(line[:hit.start()] + " " + line[hit.end():]):
                return True
    return False
SERVICE_JD_RE = re.compile(
    r"\b(is an? (global |leading |premier |trusted )*(it|technology|digital|software) "
    r"(services|consulting)( and (consulting|services))? (company|firm|provider|organi[sz]ation)|"
    r"it services (and|&) consulting (company|firm)|on behalf of (our|a) client|our client,? an? "
    r"(leading|global|well[- ]known|reputed))\b", re.I)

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


def location_ok(location, jd_text=""):
    """Accept a posting someone living in India can actually be hired into.

    This used to require the literal words "remote" AND "india" in the location
    string and never looked at the job description, which dropped every role
    tagged "Remote - Worldwide", "Remote (APAC)" or hired through an employer of
    record. It also admitted nothing about country eligibility: a posting tagged
    "Remote" that means remote-within-the-US passed, and only ~4% of remote roles
    posted outside India are open to someone living in India.

    Eligibility is now a declared field, not an inference. A country-locked
    posting is rejected even when it says "Remote"; a worldwide or EOR posting is
    accepted even when it does not say "India".

    The cities are applicant.yaml's location.accepted_cities, under every name
    postings use for them ("BLR" is Bengaluru), so the filter, the site searches
    and the apply step agree on where the candidate will work.
    """
    if not location and not jd_text:
        return False
    cities = city_re()
    if cities and cities.search(location or ""):
        return True

    blob = f"{location or ''} {jd_text or ''}"
    if knockout.US_LOCKED_REMOTE_RE.search(blob) or knockout.AUTH_WALL_RE.search(blob):
        return False
    if REMOTE_RE.search(location or "") and INDIA_RE.search(location or ""):
        return True
    # Deliberately NOT a bare `india in location` fallback: that would widen the
    # filter from the accepted cities and remote to every city in the country.
    # Only remote postings get in on an eligibility signal alone.
    return bool(REMOTE_RE.search(blob) and knockout.INDIA_OK_RE.search(blob))


def city_re():
    """The accepted cities as one pattern, or None when applicant.yaml lists none."""
    cities = applicant.accepted_cities(applicant.settings())
    if not cities:
        return None
    return re.compile(r"\b(" + "|".join(map(re.escape, cities)) + r")\b", re.I)


def candidate_years():
    """applicant.yaml work.total_years, or None."""
    return applicant.total_years(applicant.settings())


def years_lower_bound(title):
    match = YEARS_RE.search(title or "")
    return int(match.group(1)) if match else None


# How many years past the candidate's own (work.total_years) a posting may
# demand before it is over-spec.
#
# One, measured on real data 2026-11-23 with seven years on file: a cap of 7
# removed 22 of 77 review-bar postings against 7 at a cap of 8, and the extra
# 15 were all asking for exactly eight - Sarvam AI (89), DeepIntent (88), Twilio
# (85), Morgan Stanley (85), Okta, Zscaler. Losing a role by one stated year is
# a worse error than reading one. A cap of 8 still drops every genuine 9-10
# year wall. Override the cap itself with PILOT_MAX_YEARS.
OVER_SPEC_SLACK = 1

# A requirement is realistically 1-20 years. Anything larger is prose about the
# company ("we have done that for 90 years"), not a bar the candidate must clear.
PLAUSIBLE_MAX_YEARS = 20

# "10+ years", "7-10 years", "6 to 10 yrs", "8-12 Yrs". Group 1 is the LOWER
# bound, which is the only number that matters: a posting asking for "7-10
# years" wants a minimum of seven and he has seven.
YEARS_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:\+|\s*(?:to|-|–|—)\s*(\d{1,2}))?\s*\+?\s*(?:yrs?|years?)\b",
    re.I,
)


def required_years(text):
    """The most years this posting demands as a MINIMUM, or None.

    Every "N years" mention contributes its lower bound, and the largest of
    those wins: a JD asking "3+ years Kubernetes" and "10+ years overall" is
    gated by the ten. Reading the top of a range instead would throw away
    "7-10 years" and "8-12 years" postings a seven-year candidate is squarely
    qualified for - on the real data that was four of the five highest-scoring
    matches.
    """
    bounds = [int(m.group(1)) for m in YEARS_RANGE_RE.finditer(text or "")
              if int(m.group(1)) <= PLAUSIBLE_MAX_YEARS]
    return max(bounds) if bounds else None


def max_years():
    """The most years a posting may ask for, or None (no cap) when the
    candidate's years are not on file."""
    try:
        return int(os.environ["PILOT_MAX_YEARS"])
    except (KeyError, ValueError):
        years = candidate_years()
        return None if years is None else years + OVER_SPEC_SLACK


def experience_ok(title, jd_text="", cap=None):
    """Reject a posting whose minimum demand is past what the candidate can claim.

    A posting that states no years requirement passes: silence is not a wall,
    and most postings never name a number at all.
    """
    low = required_years(f"{title or ''}\n{jd_text or ''}")
    cap = max_years() if cap is None else cap
    return low is None or cap is None or low <= cap


# Sai, 2026-11-27, with seven years: senior roles asking 5-7 years are where he
# gets shortlisted; staff/lead/principal titles and 8+ year asks are reaches at
# good product companies. So: asks within two years below the candidate's own
# are a plus, asks above them a minus. A nudge on the apply priority, not a
# filter: a staff role that fits much better than anything else still goes out.
STRETCH_TITLE_RE = re.compile(r"\b(staff|principal|lead|distinguished)\b", re.I)
LEVEL_NUDGE = 5
SWEET_SPOT_YEARS = 2


def level_nudge(title, jd_text=""):
    """Points to add to the fit score when deciding what to apply to first."""
    if STRETCH_TITLE_RE.search(title or ""):
        return -LEVEL_NUDGE
    years, have = required_years(f"{title or ''}\n{jd_text or ''}"), candidate_years()
    if years is None or have is None:
        return 0
    if years > have:
        return -LEVEL_NUDGE
    return LEVEL_NUDGE if years >= have - SWEET_SPOT_YEARS else 0


# A title that itself asks for fewer years than this many below the candidate's
# is a junior posting: "Business Intelligence Engineer (2-4 years)" for seven.
JUNIOR_GAP_YEARS = 3


def seniority_ok(title):
    if EXCLUDE_LEVEL_RE.search(title or ""):
        return False
    low, have = years_lower_bound(title), candidate_years()
    return low is None or have is None or low >= have - JUNIOR_GAP_YEARS


def function_ok(title):
    if EXCLUDE_FUNCTION_RE.search(title or ""):
        return False
    return bool(ENGINEERING_RE.search(title or ""))


def company_ok(company, jd_text=""):
    """A product company (or an in-house tech team), not a services, consulting,
    outsourcing or staffing firm."""
    normalized = normalize_company(company)
    if not normalized:
        return False
    words = normalized.split()
    for blocked in SERVICE_COMPANIES:
        if normalized == blocked or normalized.startswith(blocked + " "):
            return False
        if " " not in blocked and blocked in words:
            return False
    if SERVICE_NAME_RE.search(company or ""):
        return False
    text = jd_text or ""
    return not (SERVICE_INDUSTRY_RE.search(text) or services_described(text)
                or SERVICE_JD_RE.search(text))


# Sai, 2026-11-28: "skip jobs below my current ctc". A posting that states its pay
# and tops out below the current CTC (applicant.yaml compensation.current_lpa) is
# dropped. Only a rupee figure in the same sentence as a pay word counts: "Salary:
# 25-40 Lacs" (Naukri), "Compensation Range: ₹6-10 LPA", "Base Pay Range
# ₹33,23,700-₹40,62,300 INR". A posting that hides its pay passes, and so does one
# that quotes a single figure that is not a ceiling (a band's midpoint), dollars,
# crores, or a monthly amount.
PAY_WORD_RE = re.compile(r"\b(salary|compensation|ctc|pay|package|remuneration|budget)\b", re.I)
NOT_A_CEILING_RE = re.compile(r"\b(midpoint|mid-point|median|average)\b", re.I)
SENTENCE_END_RE = re.compile(r"[.!?](?:\s|$)")
PAY_LOOKBACK = 100
_RS = r"(?:₹|\binr\b|\brs\b\.?)"
_LAKHS = r"(\d{1,3}(?:\.\d{1,2})?)"
_LAKH_UNIT = r"(?:lpa|lakhs?|lacs?|l)\b"
_RUPEES = r"(\d{1,3}(?:,\d{2,3})+|\d{6,9})"
_ANNUAL = r"(?:\s*(?:/\s*(?:yr|year|annum)|p\.?\s?a\.?|per annum|inr))?"
_TO = r"\s*(?:-|–|—|to)\s*"
LAKH_RANGE_RE = re.compile(  # 25-40 Lacs, 25 LPA - 30 LPA, ₹6–10 LPA, ₹45L–₹60L
    rf"(?<![\d.,])(?:{_RS}\s*)?{_LAKHS}\s*(?:{_LAKH_UNIT})?{_TO}(?:{_RS}\s*)?{_LAKHS}\s*{_LAKH_UNIT}",
    re.I)
LAKH_CEILING_RE = re.compile(  # up to 30 LPA
    rf"\b(?:up\s*to|upto|max(?:imum)?)\s*:?\s*(?:{_RS}\s*)?{_LAKHS}\s*{_LAKH_UNIT}", re.I)
RUPEE_RANGE_RE = re.compile(  # ₹33,23,700—₹40,62,300 INR, INR 45,00,000 - 60,00,000
    rf"(?<![\d.,])(?:{_RS}\s*)?{_RUPEES}{_ANNUAL}{_TO}(?:{_RS}\s*)?{_RUPEES}(?:\s*inr\b)?", re.I)
RS_RE = re.compile(_RS, re.I)
PER_PERIOD_RE = re.compile(r"\s*(?:/|per|a|an)\s*(?:month|mo|week|wk|day|hour|hr)\b", re.I)
LAKH = 100_000


def _pay_figures(text):
    """(start, end, top in lakhs) for each rupee pay figure in the text."""
    for m in LAKH_RANGE_RE.finditer(text):
        yield m.start(), m.end(), max(float(m.group(1)), float(m.group(2)))
    for m in LAKH_CEILING_RE.finditer(text):
        yield m.start(), m.end(), float(m.group(1))
    for m in RUPEE_RANGE_RE.finditer(text):
        if not RS_RE.search(m.group(0)):
            continue             # bare big numbers: not money until a ₹ or INR says so
        top = max(int(m.group(1).replace(",", "")), int(m.group(2).replace(",", "")))
        if top >= LAKH:
            yield m.start(), m.end(), top / LAKH


def _about_pay(before):
    """True when the text just before a figure makes it pay: a pay word in the same
    sentence, on the figure's line or the line above ("Base salary range:\\n₹...")."""
    words = list(PAY_WORD_RE.finditer(before))
    if not words:
        return False
    lead = before[words[-1].start():]
    if SENTENCE_END_RE.search(lead) or re.sub(r"\n\s*", "\n", lead).count("\n") > 1:
        return False
    return not NOT_A_CEILING_RE.search(SENTENCE_END_RE.split(before)[-1])


def stated_pay_lpa(text):
    """The most a posting says it pays, in lakhs a year, or None when it does not say."""
    text = text or ""
    tops = []
    for start, end, top in _pay_figures(text):
        if not _about_pay(text[max(0, start - PAY_LOOKBACK):start]):
            continue
        if PER_PERIOD_RE.match(text, end):
            continue             # a monthly or hourly amount
        tops.append(top)
    return max(tops) if tops else None


def pay_floor():
    """The current CTC in lakhs a year, or None (no pay rule) when it is not on file."""
    value = applicant.current_ctc_lpa(applicant.settings())
    return float(value) if value else None


def pay_ok(text, floor=None):
    floor = pay_floor() if floor is None else floor
    top = stated_pay_lpa(text)
    return not floor or top is None or top >= floor


def is_fresh(posted_at, today, max_age_days=21):
    if not posted_at:
        return True
    try:
        posted = date.fromisoformat(posted_at[:10])
    except ValueError:
        return True
    return posted >= today - timedelta(days=max_age_days)


RULES = [
    ("location", lambda j, today: location_ok(j.location,
                                              getattr(j, "jd_text", "") or "")),
    ("seniority", lambda j, today: seniority_ok(j.title)),
    ("over-spec", lambda j, today: experience_ok(j.title,
                                                 getattr(j, "jd_text", "") or "")),
    ("function", lambda j, today: function_ok(j.title)),
    ("company", lambda j, today: company_ok(j.company, getattr(j, "jd_text", "") or "")),
    ("pay", lambda j, today: pay_ok(getattr(j, "jd_text", "") or "")),
    ("stale", lambda j, today: is_fresh(j.posted_at, today)),
]


def apply_rules(jobs, today):
    """(survivors, [(job, reason)]), one posting per role.

    Postings group by company and title, and a copy that passes every rule
    beats one that fails: a role posted for Noida and Bangalore keeps its
    Bangalore copy instead of losing it to whichever city was posted last (17
    roles were stuck that way on 2026-12-01, InMobi and PayPal among them).
    Of the passing copies one board's are kept, the board with the most
    distinct descriptions and then the newest. So a LinkedIn repost of a
    Greenhouse role counts once, but Microsoft's six different "Senior Software
    Engineer" teams are six roles. Identical text on one board (a posting per
    city) is one role. A group with no passing copy reports its newest posting.
    """
    groups = {}
    for job in jobs:
        reason = next((name for name, rule in RULES if not rule(job, today)), None)
        key = (normalize_company(job.company), normalize_title(job.title))
        groups.setdefault(key, []).append((job, reason))
    survivors, rejections = [], []
    for members in groups.values():
        boards = {}
        for job, reason in members:
            if reason is None:
                roles = boards.setdefault(getattr(job, "source", ""), {})
                text = getattr(job, "jd_text", "") or ""
                if text not in roles or _posted(job) > _posted(roles[text]):
                    roles[text] = job
        if boards:
            best = max(boards.values(),
                       key=lambda roles: (len(roles), max(map(_posted, roles.values()))))
            survivors.extend(best.values())
        else:
            rejections.append(max(members, key=lambda member: _posted(member[0])))
    return survivors, rejections


def _posted(job):
    return job.posted_at or ""
