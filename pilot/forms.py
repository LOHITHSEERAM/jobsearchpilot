"""Decide what to type into one application form. Pure: no I/O, no browser.

Input is a list of fields, normalised the same way for every ATS:

    {"key": "question_123", "label": "Are you legally authorized ...?",
     "kind": "text|textarea|email|tel|url|number|date|select|multiselect|radio|
              checkbox|file|location|combobox",
     "required": True, "options": ["Yes", "No"], "section": None,
     "maxlength": None, "hint": None}

`hint` lets an adapter pin a concept it knows structurally (Greenhouse's
`#country` is the phone country picker, whatever its label says).

Output is a plan: what to fill, what was deliberately left blank, what blocks
submission, and which questions need written prose. The decisive rule is the
one the old fill-only design was built on and that auto-submit makes
non-negotiable: a REQUIRED question with no fact behind it blocks the
submission. It is never answered with a guess, because an application cannot be
recalled once it lands in the employer's ATS.

Every answer here traces to applicant.yaml (what the candidate said) or to a
fact derivable from it (start date = today + notice). Choice fields are only
ever set to one of the control's own options; a value with no matching option
is reported, never coerced.
"""
import math
import re

from . import applicant

YES_RE = re.compile(r"^(yes|y|true|i (do|am|have|will|can|agree|acknowledge|confirm|consent|accept))\b")
NO_RE = re.compile(r"^(no|n|false|none|i (do not|don't|am not|have not|haven't|will not|won't|cannot|can't))\b")
DECLINE_RE = re.compile(r"(decline|don'?t wish|do not wish|prefer not|not to (say|answer|disclose)|rather not|choose not)")
YES_NO_Q = re.compile(r"^\W*(are|is|do|does|have|has|will|can) you\b")

GENERIC_TEXT_KINDS = {"text", "textarea", "email", "tel", "url", "number", "date"}
CHOICE_KINDS = {"select", "multiselect", "radio", "checkbox", "combobox", "location"}

FOREIGN = {
    "US": r"\b(united states|usa|america)\b|\bu\.s\.(a\.)?",
    "Canada": r"\bcanad",
    "UK": r"\b(united kingdom|britain|england)\b|\bu\.k\.",
    "EU": r"\b(european union|europe|eea)\b",
    "Australia": r"\baustralia",
    "Singapore": r"\bsingapore",
}
# Bare abbreviations only count in capitals: "authorized to work in the US" is
# the United States, "sponsorship to work with us" is not.
FOREIGN_CAPS = {"US": r"\bUSA?\b", "UK": r"\bUK\b", "EU": r"\bEU\b"}

# Ordered: the first matching rule wins, so narrower questions come first
# ("require sponsorship ... employment visa" must not read as work authorisation,
# "If you selected Other please tell us how you learned" must not read as the
# how-did-you-hear question it follows).
RULES = [
    ("conditional", r"^\W*(if (yes|no|so|other|applicable|you (selected|answered|chose|were|have|are))|"
                    r"please (specify|describe|explain|list) (if|the reason)|if ['\"]?(yes|no|other))"),
    ("consent", r"\b(i (agree|acknowledge|accept|certify|confirm|consent|understand|authori[sz]e|attest)|"
                r"acknowledge|consent|privacy (policy|notice|statement)|terms (and|&) conditions|"
                r"data (processing|protection|privacy)|by (checking|submitting|clicking|applying|ticking)|gdpr|"
                r"confidential information|background (check|verification|screening)|"
                r"(interviews?|calls?|sessions?|conversations?) (may|will) be recorded)"),
    ("referral", r"\brefer(red|ral)\b|who referred"),
    ("currently_employed", r"^\W*are you (currently |presently )?(employed|working)( anywhere| at present| now)?\W*$|"
                           r"current employment status"),
    ("how_heard", r"how did you (hear|learn|find|come across|discover)|where did you (hear|find|learn|see)|"
                  r"hear about (us|this|the)|learn(ed|t)? about (us|this|the)|source of (application|this)"),
    # "at least 4 years of relevant engineering experience?" - career length, not a skill.
    ("min_years", r"^\W*do you have (at least|a minimum of|over|more than) \d+\+? years? of (relevant |professional |"
                  r"industry |work |total |software |backend |engineering )*experience\W*$"),
    ("total_years", r"^\W*(number of )?(total |overall |professional |relevant |work |industry )?(years|yrs) of "
                    r"(total |overall |professional |relevant |work |industry )?experience\W*$|"
                    r"(total|overall) (years of )?(professional |work |relevant |industry )?experience|"
                    r"how many years of (professional |work |relevant |industry |total |overall )?experience do you "
                    r"have\W*$|years of (professional|work|industry) experience|"
                    r"how many years of (overall |total )?(professional )?(backend |back-end |server-side |software )+"
                    r"(engineering |development )?experience|"
                    r"(your|total|overall) experience in (number of )?years|"
                    r"experience in (number of )?years\W*$|^\W*experience\W*$|"
                    r"^\W*(total )?experience \(?(in )?years\)?\W*$"),
    ("skill_years", r"\b(years?|yrs)\b.{0,60}\bexperience\b|\bexperience\b.{0,60}\b(years?|yrs)\b|how many years"),
    ("previously_employed", r"(previously|currently|ever|before|formerly|in the past).{0,40}"
                            r"(work(ed)? (for|at|with)|employ|contract(or|ed)|intern|provided services)|"
                            r"(former|ex|previous|current) (employee|contractor|intern|worker)|"
                            r"have you (ever )?(worked|been employed|been engaged) (for|at|with|by|here|there)\b|"
                            r"provided services to"),
    ("relatives", r"relatives?\b|family members?|related to (an?|any) (current )?(employee|staff|person|worker)|"
                  r"relationship with (an?|any) (current )?(employee|staff|person)|spouse|domestic partner"),
    ("outside_business", r"outside (business|employment|activit)|advisory|board (member|seat|position)|"
                         r"moonlight|second(ary)? (job|employment)"),
    ("government", r"procurement|contract award|government (official|employee)"),
    ("non_compete", r"non-?compete|restrictive covenant|non-?solicit"),
    ("right_to_work_source", r"source of your right to work|basis of your (right|eligibility)"),
    ("work_status", r"\bwork(ing)? status\b"),
    ("sponsorship", r"sponsor|\bvisa\b|work permit|immigration (support|status|assistance)|h-?1b"),
    ("work_authorization", r"(legally )?(authori[sz]ed|eligible|entitled|permitted) to work|"
                           r"work authori[sz]ation|(legal )?right to work|eligibility to work|"
                           # "able to work in the United States?" (Zeta Global, 2026-11-29); a
                           # country must follow, or "able to work in our office" would match
                           r"\b(able|allowed) to (legally )?work in (the )?(united states|usa|america|"
                           r"canada|united kingdom|britain|england|europe|australia|singapore|india)\b"),
    ("citizenship", r"citizenship|nationality|citizen of|are you an? .{0,25}\bnational\b|\bnational of\b|"
                    r"\bpassport\b.{0,20}\b(country|nationality|issued)|country of (your )?passport"),
    ("relocation", r"relocat"),
    ("onsite", r"on-?site|in-?office|in office|work(ing)? from (the |our )?office|hybrid|commut|"
               r"days (a|per) week (in|at|from)"),
    ("preferred_locations", r"preferred (work )?locations?|location preference|preferred offices?|"
                            r"which (of (these|our) )?(location|office)s?"),
    ("notice_period", r"notice period|how soon (can|could|would) you (join|start)|joining time|serving notice"),
    ("start_date", r"(earliest|possible|expected|available|availability).{0,20}(start|join)|start date|"
                   r"when (can|could|would) you (start|join|begin)|date of joining"),
    ("current_ctc", r"(current|present|existing|last drawn).{0,25}(ctc|salary|compensation|pay\b|package|"
                    r"remuneration|base)|\bctc\b.{0,12}\bcurrent"),
    ("expected_ctc", r"(expected|desired|target|expectation|salary expectation).{0,30}(ctc|salary|"
                     r"compensation|pay\b|package|remuneration|base)|(ctc|salary|compensation).{0,20}"
                     r"(expect|desired|target)|salary requirement"),
    ("compensation_other", r"\b(ctc|salary|compensation|bonus|equity|variable pay|stock|esop|remuneration)\b"),
    ("current_company", r"(current|present|most recent|latest) (company|employer|organi[sz]ation)|"
                        r"^\W*(company|employer|organi[sz]ation)( name)?\W*$"),
    ("current_title", r"(current|present|most recent|latest) (job |role |position )?(title|role|designation|"
                      r"position)|^\W*(job )?title\W*$|^\W*designation\W*$"),
    ("home_address", r"home address|residential address|full address|mailing address|permanent address|"
                     r"current address"),
    ("address_line1", r"address line ?1|street address|^\W*address\W*$|address 1"),
    ("address_line2", r"address line ?2|address 2|apartment|suite\b"),
    ("postal_code", r"postal|zip|pin ?code|^\W*pin\W*$|post ?code"),
    ("state", r"^\W*(state|province)|province|state/region|^\W*region\W*$"),
    ("city_state", r"city and state|city, state|city/state"),
    ("city", r"^\W*(current )?(city|town)( name)?\W*$|city/town"),
    ("country", r"^\W*country( of residence)?\W*$|country of residence"),
    ("location", r"location|where are you (currently )?(based|located)|(city|place) of residence|"
                 r"primary residence|where do you (currently )?(live|reside)|current city|based (in|out of)"),
    ("age_18", r"(18|eighteen) (years|yrs)|age of (18|majority)|over 18|at least 18"),
    ("date_of_birth", r"date of birth|birth ?date|\bdob\b"),
    ("graduation_year", r"graduat(ion|ed).{0,20}(year|date)|year of (graduation|passing|completion)|passing year"),
    ("degree", r"\bdegree\b|qualification|education level|highest (level of )?education"),
    ("discipline", r"discipline|\bmajor\b|field of study|speciali[sz]ation|\bbranch\b"),
    ("school", r"school|university|college|institut"),
    ("pronouns", r"pronoun"),
    ("orientation", r"sexual orientation"),
    ("lgbtq", r"lgbt|queer"),
    ("transgender", r"transgender|identify as trans"),
    ("hispanic", r"hispanic|latin[oax]"),
    ("gender", r"\b(gender|sex)\b"),
    ("race", r"\b(race|racial|ethnic|ethnicity)"),
    ("veteran", r"veteran|military|armed forces"),
    ("disability", r"disabilit|handicap"),
    ("age_range", r"\bage\b|how old"),
    ("linkedin", r"^\W*linked ?in( (profile|url|link|page|account))*( url| link)?\W*$|linked ?in (profile|url|link)"),
    ("github", r"^\W*git ?hub( (profile|url|link|username|handle|account))*( url| link)?\W*$|git ?hub (profile|url|link|username|handle)"),
    ("other_link", r"(other|additional) (social )?(link|url|profile|website)|^\W*(twitter|x)( url| profile| handle)?\W*$"),
    ("website", r"^\W*(personal )?(website|portfolio|blog|personal site)( url| link)?\W*$|(website|portfolio) (url|link)|portfolio or personal website"),
    ("email", r"e-?mail"),
    ("phone", r"phone|mobile|contact (no|number)|whatsapp|\bcell\b"),
    ("preferred_name", r"preferred (first )?name|nick ?name|name you (go|prefer)"),
    ("middle_name", r"middle name"),
    ("first_name", r"^\W*(legal )?first name|given name|^\W*first\W*$"),
    ("last_name", r"^\W*(legal )?(last name|surname|family name)|^\W*last\W*$"),
    ("full_name", r"^\W*(your |full |legal |candidate )?(full )?name\b(?!.{0,40}(company|employer|school|"
                  r"refer|manager|recruit|person|vendor|university))"),
    ("cover_letter", r"cover letter"),
    ("why_company", r"why (do you want|are you interested|would you like|.{0,40}(join|work (at|for|with)))|"
                    r"what (interests|excites|attracts|draws) you|motivat|why this (role|company|position|team)|"
                    r"interest(ed)? in (this|the|our) (role|position|company|team)"),
    ("reason_for_change", r"reason (for|of) (leaving|change|switch|looking)|why are you (leaving|looking|considering)"),
    ("additional_info", r"additional information|anything else|is there anything|^\W*(comments?|notes?)\W*$"),
    ("written", r"tell us|describe|walk us through|share (an|a|some)|example of|explain|elaborate|"
                r"what (is|was|are|were) (the|your) (most|biggest|hardest|proudest)"),
]
COMPILED = [(concept, re.compile(pattern, re.I)) for concept, pattern in RULES]

DEMOGRAPHIC = {"gender", "race", "hispanic", "veteran", "disability", "lgbtq", "orientation",
               "transgender", "pronouns", "age_range"}
PROSE = {"why_company", "reason_for_change", "written", "skill_years", "cover_letter"}


def norm(text):
    text = (text or "").replace("’", "'").replace("‘", "'").replace(" ", " ")
    text = re.sub(r"[\*✱]+", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


def classify(field):
    """The concept a field asks about, from its structure and visible label."""
    if field.get("hint"):
        return field["hint"]
    kind = field.get("kind")
    label = norm(field.get("label"))
    key = (field.get("key") or "").lower()
    if kind == "file":
        if re.search(r"cover", label + " " + key):
            return "cover_letter"
        if re.search(r"resume|\bcv\b|curriculum", label + " " + key):
            return "resume"
        return "file_other"
    for concept, pattern in COMPILED:
        if pattern.search(label):
            return concept
    if field.get("section") == "demographic":
        return "demographic_other"
    if kind == "textarea":
        return "written"
    return "unknown"


# ---------------------------------------------------------------------------
# Option matching. Only ever returns one of the control's own options.

class Choice:
    """Option patterns in priority order, plus the text to type when the field
    is free text instead of a list."""

    def __init__(self, patterns, text=None, query=None, many=False):
        self.patterns = [re.compile(p, re.I) for p in patterns]
        self.text = text
        self.query = query or text
        self.many = many

    def __repr__(self):
        return f"Choice({[p.pattern for p in self.patterns]!r}, text={self.text!r})"


class Range:
    """A number to place in a ranged option ("5-7 years", "30 days or less")."""

    def __init__(self, value, unit, text):
        self.value, self.unit, self.text = float(value), unit, text

    def __repr__(self):
        return f"Range({self.value} {self.unit})"


def option_range(text, unit):
    """(low, high) a ranged option covers, inclusive, in `unit` (days|years|lpa)."""
    t = norm(text)
    if unit == "days" and re.search(r"immediate|already serving|no notice|^0 days", t):
        return (0.0, 0.0)
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", t)]
    if not nums:
        return None
    scale = 30.0 if unit == "days" and re.search(r"month", t) and not re.search(r"day", t) else 1.0
    nums = [n * scale for n in nums]
    if re.search(r"more than|over|above|greater than|beyond|exceed", t):
        return (nums[0] + 1e-9, math.inf)
    if re.search(r"\+|or more|and above|at least|minimum", t):
        return (nums[0], math.inf)
    if re.search(r"less than|under|below|fewer than", t):
        return (0.0, nums[0] - 1e-9)
    if re.search(r"up ?to|within|or less|and below|at most|maximum", t):
        return (0.0, nums[0])
    if len(nums) >= 2:
        return (min(nums[0], nums[1]), max(nums[0], nums[1]))
    return (nums[0], nums[0])


LIST_MARKER = re.compile(r"^[\-\u2013\u2014\u2022\u00b7\s]+")


def match_option(want, options):
    """The option that answers `want`, or None. Never coerces."""
    if not options:
        return None
    # "- Yes", "-Built and operated...": a list marker is not part of the answer.
    normed = [(option, LIST_MARKER.sub("", norm(option))) for option in options]
    if isinstance(want, bool):
        pattern = YES_RE if want else NO_RE
        hits = [o for o, n in normed if pattern.search(n)]
        # "Yes - I currently work at X" vs "Yes - Previous Full-Time Employee":
        # a bare boolean must not pick between several different yeses.
        return hits[0] if len(hits) == 1 else None
    if isinstance(want, Choice):
        for pattern in want.patterns:
            for option, n in normed:
                if pattern.search(n):
                    return option
        return None
    if isinstance(want, Range):
        best = None
        for option, n in normed:
            bounds = option_range(n, want.unit)
            if bounds and bounds[0] <= want.value <= bounds[1]:
                width = bounds[1] - bounds[0]
                if best is None or width < best[0]:
                    best = (width, option)
        return best[1] if best else None
    target = norm(str(want))
    for option, n in normed:
        if n == target:
            return option
    for option, n in normed:
        if n.startswith(target) and not n[len(target):len(target) + 1].isalnum():
            return option
    return None


def decline_option(options):
    for option in options or []:
        if DECLINE_RE.search(norm(option)):
            return option
    return None


# ---------------------------------------------------------------------------
# Resolvers. Each returns ("fill", value, source) | ("skip", reason) |
# ("block", reason) | ("write", reason).

def _fill(value, source="applicant.yaml"):
    return ("fill", value, source)


def _missing(what):
    return ("block", f"no fact on file for {what}")


def job_country(job):
    location = norm((job or {}).get("location"))
    for country, pattern in FOREIGN.items():
        if re.search(pattern, location) and not re.search(r"india", location):
            return country
    return "India"


def foreign_country_in(label):
    for country, pattern in FOREIGN.items():
        if re.search(pattern, norm(label)):
            return country
    for country, pattern in FOREIGN_CAPS.items():
        if re.search(pattern, label or ""):
            return country
    return None


def job_in_accepted_city(facts, job):
    """In an accepted city, under any of its names ("BLR" is Bengaluru), the
    same test the job filter applies."""
    location = norm((job or {}).get("location"))
    cities = [norm(c) for c in applicant.accepted_cities(facts)]
    return any(city and city in location for city in cities)


def job_is_remote(job):
    return bool(re.search(r"remote|work from home|anywhere", norm((job or {}).get("location"))))


def employer_match(company, facts):
    company = norm(company)
    for employer in (facts.get("work") or {}).get("employers") or []:
        e = norm(employer)
        if e and (e == company or re.search(rf"\b{re.escape(e)}\b", company)
                  or re.search(rf"\b{re.escape(company)}\b", e)):
            return True
    return False


def _yes_no(flag):
    return _fill(bool(flag))


# Years with one skill are facts, read from work.skill_years in applicant.yaml and
# never estimated by the model: on 2026-11-27 a model-written "5" years of backend
# (he has 7) passed the resume check because a "5" appears elsewhere on the resume.
# A question is answered only when the skill IS its subject ("...in Java?", "years
# of Java experience"); "Java and Kafka" is not answered from the Java line.
SKILL_ALIASES = {
    "backend": r"back[- ]?end",
    "fullstack": r"full[- ]?stack",
    "go": r"go(lang)?|go \(golang\)",
    "golang": r"go(lang)?|go \(golang\)",
    "ai": r"ai|artificial intelligence|ai ?/ ?ml|ai (and|&) ml|gen(erative)? ?ai",
    "javascript": r"javascript|js",
}
SKILL_SUFFIX = r"( (development|programming|engineering|technologies|technology|stack|systems))?"


def skill_pattern(skill):
    body = SKILL_ALIASES.get(norm(skill), re.escape(norm(skill)))
    return re.compile(
        rf"\b(in|with|using|on) (the )?({body}){SKILL_SUFFIX}\W*$|"
        rf"\byears? of (hands[- ]on |professional |relevant |working |industry |practical )*"
        rf"({body}){SKILL_SUFFIX} experience\b|"
        rf"^\W*({body}){SKILL_SUFFIX} (experience )?\(?(in )?(years|yrs)\)?\W*$")


def skill_years_on_file(label, facts):
    """Years with the skill this question is about, from work.skill_years, or None."""
    table = (facts.get("work") or {}).get("skill_years") or {}
    text = norm(label)
    hits = [years for skill, years in table.items() if skill_pattern(skill).search(text)]
    return min(hits) if hits else None


def _years_text(years):
    return str(int(years)) if float(years).is_integer() else str(years)


def resolve(concept, field, facts, job, ctx):
    ident = facts.get("identity") or {}
    addr = facts.get("address") or {}
    work = facts.get("work") or {}
    edu = facts.get("education") or {}
    loc = facts.get("location") or {}
    auth = facts.get("authorization") or {}
    attest = facts.get("attestations") or {}
    demo = facts.get("demographics") or {}
    policy = facts.get("policy") or {}
    label = norm(field.get("label"))
    raw_label = field.get("label") or ""

    if concept == "resume":
        return _fill(ctx["resume_path"], "resume") if ctx.get("resume_path") else \
            ("block", "no resume file to attach")
    if concept in ("cover_letter", "file_other"):
        return ("skip", "no cover letter or other attachment is sent")
    if concept == "first_name":
        return _fill(ident.get("first_name"))
    if concept == "last_name":
        return _fill(ident.get("last_name"))
    if concept == "preferred_name":
        return _fill(ident.get("preferred_name") or ident.get("first_name"))
    if concept == "middle_name":
        return ("skip", "no middle name")
    if concept == "full_name":
        return _fill(applicant.full_name(facts))
    if concept == "email":
        return _fill(ident.get("email"))
    if concept == "phone":
        code, national, pretty = applicant.phone_parts(facts)
        return _fill(national if ctx.get("phone_country_set") else pretty)
    if concept == "phone_country":
        return _fill(Choice([r"^india\b", r"\bindia\b"], text="India"))
    if concept == "linkedin":
        return _fill(ident["linkedin"]) if ident.get("linkedin") else _missing("LinkedIn")
    if concept == "github":
        return _fill(ident["github"]) if ident.get("github") else ("skip", "no GitHub on file")
    if concept == "website":
        if ident.get("website"):
            return _fill(ident["website"])
        if field.get("required") and ident.get("linkedin"):
            return _fill(ident["linkedin"], "applicant.yaml (LinkedIn as website)")
        return ("skip", "no website on file")
    if concept == "other_link":
        return ("skip", "no other link on file")

    if concept == "current_company":
        return _fill(work.get("current_company")) if work.get("current_company") else _missing("company")
    if concept == "current_title":
        return _fill(work.get("current_title")) if work.get("current_title") else _missing("title")
    if concept == "total_years":
        years = work.get("total_years")
        if years is None:
            return _missing("total years")
        return _fill(Range(years, "years", str(years)))
    if concept == "notice_period":
        days = applicant.notice_days(facts)
        return _fill(Range(days, "days", applicant.notice_text(facts)))
    if concept == "start_date":
        start = applicant.start_date(facts, ctx.get("today"))
        text = start.isoformat() if field.get("kind") == "date" else start.strftime("%d %B %Y")
        return _fill(text, "derived: today + notice period")
    if concept in ("current_ctc", "expected_ctc"):
        return _resolve_pay(concept, field, facts)
    if concept == "compensation_other":
        return ("block", "pay question other than current/expected CTC")

    if concept in ("home_address", "address_line1", "address_line2", "postal_code", "state",
                   "city_state", "city", "country", "location"):
        return _resolve_place(concept, field, facts, addr)
    if concept == "preferred_locations":
        cities = loc.get("accepted_cities") or []
        patterns = [rf"\b{re.escape(norm(c))}\b" for c in cities]
        if loc.get("remote_ok"):
            patterns.append(r"remote.{0,20}india|india.{0,20}remote")
        return _fill(Choice(patterns, text=", ".join(cities[:1]) or None, many=True))
    if concept == "relocation":
        if field.get("options") and not _is_yes_no(field["options"]):
            return ("block", "relocation question with unusual options")
        # "Are you located in, or able to relocate to, Bengaluru?" - he lives there.
        cities = [norm(c) for c in loc.get("accepted_cities") or []]
        if any(c and re.search(rf"\b{re.escape(c)}\b", label) for c in cities):
            return _yes_no(True)
        if re.search(r"\b(located|based|living|live|reside)\b", label) and job_in_accepted_city(facts, job):
            return _yes_no(True)
        return _yes_no(loc.get("willing_to_relocate"))
    if concept == "min_years":
        years, need = work.get("total_years"), re.search(r"(\d+)\+? years?", label)
        if years is None or not need:
            return _missing("total years")
        have, want = int(years), int(need.group(1))
        return _yes_no(have > want if re.search(r"\b(over|more than)\b", label) else have >= want)
    if concept == "onsite":
        if job_in_accepted_city(facts, job) or job_is_remote(job):
            return _yes_no(loc.get("onsite_ok", True))
        return ("block", "onsite question for a job outside your accepted cities")

    if concept == "work_authorization":
        country = foreign_country_in(raw_label) or job_country(job)
        return _yes_no(country in (auth.get("authorized_countries") or []))
    if concept == "sponsorship":
        country = foreign_country_in(raw_label) or job_country(job)
        if country == "India":
            return _yes_no(auth.get("needs_sponsorship_in_india", False))
        return _yes_no(country not in (auth.get("authorized_countries") or []))
    if concept == "right_to_work_source":
        if job_country(job) == (auth.get("citizenship") or "India"):
            return _fill(Choice([r"^citizen", r"\bcitizen\b"], text="Citizen"))
        return ("block", "right-to-work basis for a job outside your citizenship")
    if concept == "citizenship":
        citizenship = auth.get("citizenship")
        if not citizenship:
            return _missing("citizenship")
        if YES_NO_Q.search(label):
            # "Are you an India national?" asks about one country, not which one.
            asked = foreign_country_in(raw_label) or ("India" if re.search(r"\bindia", label)
                                                     else job_country(job))
            return _yes_no(asked == citizenship)
        # "Passport Country" wants the country; "Nationality" the adjective. India
        # allows no dual citizenship, so his passport country is his citizenship.
        text = citizenship if re.search(r"\bcountry\b", label) else "Indian"
        return _fill(Choice([rf"^{re.escape(norm(citizenship))}", r"^indian\b"], text=text))
    if concept == "work_status":
        citizenship = auth.get("citizenship")
        country = foreign_country_in(raw_label) or job_country(job)
        if not citizenship or country != citizenship:
            return ("block", "work status asked for a country you are not a citizen of")
        who = "Indian citizen" if citizenship == "India" else f"Citizen of {citizenship}"
        return _fill(Choice([r"\bcitizen\b", r"no (visa|sponsorship)"],
                            text=f"{who}, authorized to work in {country}; no visa sponsorship needed"))

    if concept == "previously_employed":
        if employer_match((job or {}).get("company"), facts):
            return ("block", "you have worked here: answer this one yourself")
        return _fill(Choice([r"^no\b", r"^never\b", r"^i have not\b"], text="No"))
    if concept in ("relatives", "outside_business", "government"):
        key = {"relatives": "relatives_at_company", "outside_business": "outside_business_activities",
               "government": "government_procurement"}[concept]
        if key not in attest:
            return _missing(key.replace("_", " "))
        return _yes_no(attest[key])
    if concept == "non_compete":
        return ("block", "non-compete question: answer it yourself")
    if concept == "referral":
        if field.get("kind") in CHOICE_KINDS and _is_yes_no(field.get("options")):
            return _yes_no(False)
        return ("skip", "not referred")
    if concept == "how_heard":
        if (job or {}).get("discovered_via") == "linkedin" or (job or {}).get("source") == "linkedin":
            return _fill(Choice([r"linked ?in", r"job board|online", r"^other\b"], text="LinkedIn"))
        return _fill(Choice([r"career.{0,12}(site|page|web)|company.{0,12}(site|web|page)|website",
                             r"job board|online job|internet|online", r"^other\b"],
                            text="Company careers page"))
    if concept == "currently_employed":
        return _yes_no(bool(work.get("current_company")))
    if concept == "age_18":
        return _yes_no(True)
    if concept == "date_of_birth":
        return _missing("date of birth")

    if concept == "degree":
        level = norm(edu.get("degree_level") or "")
        patterns = [r"^bachelor'?s?\b", r"bachelor", r"\bb\.?\s?e\b|\bb\.?\s?tech\b", r"engineer"] \
            if "bachelor" in level else [rf"^{re.escape(level)}"]
        return _fill(Choice(patterns, text=edu.get("degree"))) if edu.get("degree") else _missing("degree")
    if concept == "discipline":
        d = norm(edu.get("discipline"))
        return _fill(Choice([rf"^{re.escape(d)}$", re.escape(d), r"computer (science|engineering)"],
                            text=edu.get("discipline"))) if d else _missing("discipline")
    if concept == "school":
        s = norm(edu.get("school"))
        return _fill(Choice([rf"^{re.escape(s)}", r"^other\b"], text=edu.get("school"))) if s \
            else _missing("school")
    if concept == "education_start_year":
        year = edu.get("start_year")
        return _fill(str(year)) if year else _missing("education start year")
    if concept == "graduation_year":
        year = edu.get("graduation_year")
        return _fill(str(year)) if year else _missing("graduation year")

    if concept in DEMOGRAPHIC or concept == "demographic_other":
        return _resolve_demographic(concept, field, demo)

    if concept == "consent":
        if not field.get("required"):
            return ("skip", "optional consent left unticked")
        if not policy.get("tick_required_consents"):
            return ("block", "consent required and policy says not to tick consents")
        return _fill(Choice([r"^(yes|i agree|agree|i acknowledge|acknowledge|i accept|accept|i consent|"
                             r"consent|i confirm|confirm|i understand|i certify)\b",
                             r"acknowledge|agree|accept|consent|confirm"], text="Yes"),
                     "policy: tick required consents")
    if concept == "conditional":
        return ("skip", "follow-up question for an answer we did not give")
    if concept == "additional_info":
        return ("skip", "optional extra information")
    if concept == "skill_years":
        years = skill_years_on_file(field.get("label"), facts)
        if years is not None:
            return _fill(Range(years, "years", _years_text(years)), "applicant.yaml work.skill_years")
        if not field.get("required"):
            return ("skip", "optional, and no years on file for this skill")
        return ("block", "no years on file for this skill (add it to work.skill_years)")
    if concept in PROSE:
        if not field.get("required"):
            return ("skip", "optional written question")
        written = (ctx.get("written") or {}).get(field["key"])
        if written:
            return _fill(written, "written: model, checked against resume")
        if not policy.get("write_free_text"):
            return ("block", "needs a written answer and policy says not to write one")
        return ("write", "needs a written answer")
    return ("block" if field.get("required") else "skip", "question not recognised")


def _is_yes_no(options):
    normed = [norm(o) for o in options or []]
    return any(YES_RE.search(n) for n in normed) and any(NO_RE.search(n) for n in normed)


def _resolve_pay(concept, field, facts):
    label = norm(field.get("label"))
    if re.search(r"usd|\$|eur|€|gbp|£|dollar|euro|pound", label):
        return ("block", "pay asked in a currency other than INR")
    comp = facts.get("compensation") or {}
    if re.search(r"\b(fixed|base)\b", label) and not comp.get("fixed_equals_total"):
        key = "current_fixed_lpa" if concept == "current_ctc" else "expected_fixed_lpa"
        if comp.get(key) is None:
            return ("block", "asks FIXED pay; only total CTC is on file")
        text = applicant.lpa(comp[key])
        return _fill(Range(comp[key], "lpa", text)) if field.get("kind") in CHOICE_KINDS \
            and field.get("options") else _fill(text)
    if concept == "current_ctc":
        value = applicant.current_ctc_lpa(facts)
        if value is None:
            return _missing("current CTC")
        low = high = float(value)
        text = applicant.lpa(value)
    else:
        low, high = applicant.expected_ctc_range(facts)
        if low is None:
            return _missing("expected CTC")
        low, high = float(low), float(high)
        text = applicant.expected_ctc_text(facts)
    kind = field.get("kind")
    if kind in CHOICE_KINDS and field.get("options"):
        return _fill(Range(high, "lpa", text), "applicant.yaml (LPA)")
    if kind == "number":
        if re.search(r"lakh|lac|lpa", label):
            return _fill(str(int(high) if high.is_integer() else high))
        if re.search(r"inr|₹|rupee|per annum|annual", label):
            return _fill(str(int(high * 100_000)))
        return ("block", "numeric pay field with no unit")
    return _fill(text)


def _resolve_place(concept, field, facts, addr):
    if concept == "home_address":
        text = applicant.address_text(facts)
        return _fill(text) if addr.get("line1") else _missing("home address")
    if concept == "address_line1":
        return _fill(addr["line1"]) if addr.get("line1") else _missing("address line 1")
    if concept == "address_line2":
        return _fill(addr["line2"]) if addr.get("line2") else ("skip", "no address line 2")
    if concept == "postal_code":
        return _fill(str(addr["postal_code"])) if addr.get("postal_code") else _missing("postal code")
    if concept == "state":
        return _fill(addr["state"]) if addr.get("state") else _missing("state")
    if concept == "city":
        return _fill(addr["city"]) if addr.get("city") else _missing("city")
    if concept == "country":
        return _fill(Choice([rf"^{re.escape(norm(addr.get('country') or 'India'))}\b"],
                            text=addr.get("country") or "India"))
    if concept == "city_state":
        return _fill(f'{addr.get("city")}, {addr.get("state")}') if addr.get("city") else _missing("city")
    # location: a free-text or autocomplete "where are you based"
    city = addr.get("city")
    if not city:
        return _missing("city")
    options = field.get("options")
    if field.get("kind") in CHOICE_KINDS and options and _is_yes_no(options):
        # "Are you currently based in Bangalore?" style
        label = norm(field.get("label"))
        accepted = [norm(c) for c in (facts.get("location") or {}).get("accepted_cities") or [city]]
        named = [c for c in accepted if c in label]
        if named or "india" in label:
            return _yes_no(True)
        return ("block", "asks whether you are based somewhere else")
    aliases = [norm(c) for c in (facts.get("location") or {}).get("accepted_cities") or [city]]
    return _fill(Choice([rf"\b{re.escape(a)}\b" for a in aliases], text=applicant.city_text(facts),
                        query=city))


def _resolve_demographic(concept, field, demo):
    options = field.get("options") or []
    declined = decline_option(options)

    def decline(why):
        if not field.get("required"):
            return ("skip", f"{why}: optional, left blank")
        if declined:
            return _fill(declined, "declined (no answer on file)")
        return _missing(why)

    if concept == "gender":
        gender = norm(demo.get("gender"))
        if not gender:
            return decline("gender")
        patterns = {"male": [r"^male$", r"^man$", r"^male\b", r"^man\b", r"\bmale\b"],
                    "female": [r"^female$", r"^woman$", r"^female\b", r"^woman\b"]}.get(gender, [rf"^{gender}"])
        return _fill(Choice(patterns, text=demo["gender"]))
    if concept == "race":
        ethnicity = norm(demo.get("ethnicity"))
        if not ethnicity:
            return decline("ethnicity")
        patterns = [rf"^{re.escape(ethnicity)}", re.escape(ethnicity)]
        if "asian" in ethnicity:
            patterns += [r"^asian\b", r"\basian\b(?!.*(east|southeast|pacific))"]
        return _fill(Choice(patterns, text=demo["ethnicity"]))
    if concept == "hispanic":
        if "hispanic_or_latino" not in demo:
            return decline("Hispanic/Latino")
        return _yes_no(demo["hispanic_or_latino"])
    if concept == "veteran":
        if "veteran" not in demo:
            return decline("veteran status")
        if demo["veteran"]:
            return ("block", "veteran: pick the category yourself")
        return _fill(Choice([r"^i am not a (protected )?veteran", r"not a (protected )?veteran", r"^no\b",
                             r"^none of the above"], text="No"))
    if concept == "disability":
        if "disability" not in demo:
            return decline("disability")
        if demo["disability"]:
            return _fill(Choice([r"^yes\b"], text="Yes"))
        return _fill(Choice([r"^no\b", r"do not have a disability"], text="No"))
    if concept == "lgbtq":
        if "lgbtq" not in demo:
            return decline("LGBTQ+")
        return _yes_no(demo["lgbtq"])
    if concept == "transgender":
        if "lgbtq" not in demo:
            return decline("transgender")
        if demo["lgbtq"]:
            return decline("transgender")
        return _yes_no(False)
    if concept == "orientation":
        if "lgbtq" not in demo or demo["lgbtq"]:
            return decline("sexual orientation")
        return _fill(Choice([r"^heterosexual", r"^straight", r"heterosexual|straight"], text="Heterosexual"))
    if concept == "pronouns":
        gender = norm(demo.get("gender"))
        if field.get("required") and gender == "male":
            return _fill(Choice([r"^he\b"], text="He/him"))
        return ("skip", "pronouns left blank")
    return decline(concept.replace("_", " "))


# ---------------------------------------------------------------------------

def _materialise(value, field):
    """Turn a resolved value into what is actually typed or chosen."""
    kind = field.get("kind")
    options = field.get("options") or []
    if kind == "file":
        return value, None
    if kind in CHOICE_KINDS and options:
        wants = value if isinstance(value, list) else [value]
        if isinstance(value, Choice) and value.many:
            picked = []
            for pattern in value.patterns:
                for option in options:
                    if pattern.search(norm(option)) and option not in picked:
                        picked.append(option)
            if kind not in ("multiselect", "checkbox"):
                picked = picked[:1]
            if not picked:
                return None, f"no matching option among {options[:6]}"
            return (picked if kind in ("multiselect", "checkbox") else picked[0]), None
        chosen = [match_option(w, options) for w in wants]
        if any(c is None for c in chosen):
            return None, f"no matching option for {value!r} among {options[:6]}"
        return (chosen if kind in ("multiselect", "checkbox") else chosen[0]), None
    if kind in CHOICE_KINDS and not options:
        # A combobox whose options only appear once opened (react-select seen
        # from the extension, location, school): hand over text to type AND the
        # patterns an option must match. A bare True/False is never sent.
        if isinstance(value, bool):
            return Choice([YES_RE.pattern] if value else [NO_RE.pattern],
                          text="Yes" if value else "No"), None
        if isinstance(value, Range):
            return value.text, None
        return value, None
    if isinstance(value, bool):
        return ("Yes" if value else "No"), None
    if isinstance(value, Choice):
        return value.text, (None if value.text else "no text form for this answer")
    if isinstance(value, Range):
        if kind == "number":
            return str(int(value.value) if value.value.is_integer() else value.value), None
        return value.text, None
    return value, None


def saved_answer(field, facts):
    """The candidate's own answer to this exact question from applicant.yaml
    `answers:` ({question: regex on the label, answer: ...}), or None. These
    win over every rule: they are facts he gave for a question no rule knows."""
    label = norm(field.get("label"))
    for entry in facts.get("answers") or []:
        if re.search(entry["question"], label, re.I):
            answer = entry["answer"]
            if isinstance(answer, (int, float)) and not isinstance(answer, bool) and re.search(r"\byears?\b", label):
                return Range(answer, "years", str(answer))   # lands in "3-5 years" or is typed as "4"
            return answer
    return None


def plan(fields, facts, job, resume_path=None, written=None, today=None):
    """What to fill, skip, block or write for every field of one form."""
    ctx = {"resume_path": resume_path, "written": written or {}, "today": today,
           "phone_country_set": any(classify(f) == "phone_country" for f in fields)}
    out = {"fills": [], "skipped": [], "blocked": [], "write": []}
    for field in fields:
        concept = classify(field)
        entry = {"key": field["key"], "label": field.get("label") or "", "kind": field.get("kind"),
                 "concept": concept, "required": bool(field.get("required"))}
        saved = saved_answer(field, facts)
        outcome = ("fill", saved, "applicant.yaml answers") if saved is not None \
            else resolve(concept, field, facts, job, ctx)
        verdict = outcome[0]
        if verdict == "fill":
            value, problem = _materialise(outcome[1], field)
            if problem or value in (None, "", []):
                verdict, outcome = ("block" if field.get("required") else "skip"), \
                    (None, problem or "empty value")
            else:
                entry.update(value=_jsonable(value), source=outcome[2])
                if isinstance(value, Choice):
                    entry["pick"] = [p.pattern for p in value.patterns]
                    entry["query"] = value.query
                out["fills"].append(entry)
                continue
        if verdict == "skip" and field.get("required"):
            verdict = "block"
        reason = outcome[1]
        if verdict == "block" and not field.get("required"):
            verdict = "skip"
        entry["reason"] = reason
        {"skip": out["skipped"], "block": out["blocked"], "write": out["write"]}[verdict].append(entry)
    out["complete"] = not out["blocked"] and not out["write"]
    return out


def _jsonable(value):
    if isinstance(value, (Choice, Range)):
        return value.text
    return value


def summary(result):
    return (f'filled {len(result["fills"])} · left blank {len(result["skipped"])} · '
            f'needs writing {len(result["write"])} · blocked {len(result["blocked"])}')
