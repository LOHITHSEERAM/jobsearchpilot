"""Find the employer's own ATS posting behind a LinkedIn listing.

LinkedIn's Apply sits behind a login (and automating LinkedIn breaks its user
agreement), but most of the companies it surfaces also publish the same role on
a Greenhouse, Lever or Ashby board we already ingest - and that form needs no
account. This maps a LinkedIn listing to that posting.

A wrong match means applying to a different job than the one that scored, which
is worse than not applying at all. So a match must be the same company, a
near-identical title once seniority spellings, codes and locations are
normalised away, and UNIQUE: two same-titled postings at one company resolve to
nothing unless their descriptions clearly pick one.
"""
import re

ATS_SOURCES = ("greenhouse", "lever", "ashby")
TITLE_FLOOR = 0.86
JD_FLOOR, JD_MARGIN = 0.55, 0.15
INDIA = re.compile(r"india|bengaluru|bangalore|hyderabad|pune|chennai|mumbai|delhi|gurgaon|gurugram|"
                   r"noida|kolkata|\bind\b")

SYNONYMS = [(r"\bsr\b\.?", "senior"), (r"\bjr\b\.?", "junior"), (r"\bengg?\b\.?", "engineer"),
            (r"\bswe\b", "software engineer"), (r"\bsde\b", "software development engineer"),
            (r"\bmts\b", "member of technical staff"), (r"\bii\b", "2"), (r"\biii\b", "3"),
            (r"\biv\b", "4"), (r"\bml\b", "machine learning"), (r"\bai/ml\b", "ai machine learning")]
NOISE = re.compile(r"\b(remote|hybrid|onsite|on-site|india|bengaluru|bangalore|hyderabad|pune|chennai|"
                   r"mumbai|delhi|gurgaon|gurugram|noida|apac|emea|in|ind)\b")


def company_key(name):
    from .apply import company_key as key
    return key(name)


def title_tokens(title):
    text = (title or "").lower()
    # Requisition codes go; words in parentheses stay: "(AI Focused)" is what
    # tells one Senior Platform Engineer posting from another.
    text = re.sub(r"\[[^\]]*\]|\b[a-z]{0,4}\d{3,}[-\d]*\b|[()]", " ", text)
    for pattern, replacement in SYNONYMS:
        text = re.sub(pattern, replacement, text)
    text = NOISE.sub(" ", text)
    return set(re.findall(r"[a-z0-9\+#]+", text)) - {"and", "the", "of", "for", "a", "an", "-"}


def similarity(left, right):
    a, b = (left if isinstance(left, set) else title_tokens(left)), \
        (right if isinstance(right, set) else title_tokens(right))
    return len(a & b) / len(a | b) if a | b else 0.0


def jd_tokens(text):
    return set(re.findall(r"[a-z][a-z0-9\+#]{3,}", (text or "").lower()))


def best_match(listing, candidates):
    """The single candidate row that is the same posting, else None. Pure."""
    want = title_tokens(listing["title"])
    hits = [(similarity(want, c["title"]), c) for c in candidates]
    hits = [(s, c) for s, c in hits if s >= TITLE_FLOOR]
    if not hits:
        return None
    if len(hits) > 1 and INDIA.search((listing.get("location") or "").lower()):
        # Same title posted per region (Together AI: Remote India / US / EU).
        local = [(s, c) for s, c in hits if INDIA.search((c.get("location") or "").lower())]
        hits = local or hits
    if len(hits) == 1:
        return hits[0][1]
    listing_jd = jd_tokens(listing.get("jd_text"))
    if not listing_jd:
        return None
    scored = sorted(((similarity(listing_jd, jd_tokens(c.get("jd_text"))), c) for _, c in hits),
                    key=lambda pair: pair[0], reverse=True)
    top, runner = scored[0], scored[1]
    if top[0] >= JD_FLOOR and top[0] - runner[0] >= JD_MARGIN:
        return top[1]
    return None


def linkedin_to_ats(conn, listing):
    key = company_key(listing["company"])
    if not key:
        return None
    marks = ",".join("?" * len(ATS_SOURCES))
    rows = conn.execute(f"SELECT * FROM jobs WHERE source IN ({marks})", ATS_SOURCES).fetchall()
    candidates = [dict(r) for r in rows if company_key(r["company"]) == key]
    return best_match(dict(listing), candidates) if candidates else None
