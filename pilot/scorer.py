import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import applicant
from .models import Score

ROOT = Path(__file__).resolve().parent.parent

# The candidate's own worked examples: job descriptions with the score each
# should get, which calibrate the scale. Gitignored like applicant.yaml - they
# encode one person's stack and taste, and anyone else scored against them is
# ranked as if they were that person. Template: scoring-examples.example.md.
EXAMPLES_PATH = ROOT / "scoring-examples.md"

RUBRIC = """
TASK
You will be given one job description. Score how well it fits the engineer above on a
0-100 scale, then justify it in one sentence.

WEIGHTS
30 points, backend and platform depth. Does the role involve distributed systems,
real scale, data pipelines, infrastructure, or platform ownership? Or is it CRUD
work behind a framework? Reward evidence of scale, concurrency, reliability
engineering, and system design ownership.
25 points, stack overlap with the SKILLS in the profile above. Partial credit for
adjacent stacks the candidate could pick up quickly. Do not reward a JD that merely
lists technologies in a keyword dump.
20 points, seniority fit. The scope should match {years} years of experience at the
level the candidate is looking for, as an individual contributor with real ownership.
Penalize roles that are too junior, and penalize people-management roles: this search
is for hands-on individual contributor roles.

YEARS OF EXPERIENCE, A HARD CONSTRAINT
The candidate has {years} years. Read the job description for a stated minimum and
apply this ceiling to the final score. The ceiling overrides everything else: a perfect
stack and domain match still cannot exceed it.
Asks for {inflated} years or fewer: no penalty at all. Asking for {inflated} is normal
inflation in the Indian market and the candidate is credible for it. Do not mention it
as a gap.
Asks for {capped_low} or {capped_high} years: cap the final score at 75, and say "asks N+ years"
in gaps.
Asks for {band_above} or more years: cap the final score at 55, and say "asks N+ years"
in gaps. These roles are a different seniority band and are not worth the candidate's
time.
If the job description states no minimum, do not guess or infer one from the title.
Judge seniority from the described scope instead and do not apply any ceiling.
15 points, domain adjacency: the domains of the candidate's own experience in the
profile above, and the domains named under what they are looking for.
10 points, company quality. Product companies with real engineering culture score
well. IT services firms, staffing agencies, and body-shopping consultancies score
zero here.

CRITICAL SCORING INSTRUCTION
Many job descriptions name-drop technologies without describing any real scale or
ownership. When a JD lists Kafka or Kubernetes but never describes throughput,
system design responsibility, or ownership of a service, treat it as a keyword dump.
Score it low on backend depth and say so explicitly in the gaps list. Be skeptical
and be strict. A score above 85 should be rare and should mean this role is worth
dropping other plans to apply for today.

OUTPUT
Return an object with exactly these fields.
score: integer 0-100.
verdict: one sentence, at most 25 words, explaining the score in plain language.
matches: 2 to 5 short phrases naming what genuinely lines up. Keep each under 5
words, for example "Kafka at scale" or "fintech domain".
gaps: 0 to 4 short phrases naming what does not line up. Keep each under 5 words,
for example "Go-first team" or "no scale signal".
"""


def rubric(years):
    """RUBRIC with its years ceiling set from the candidate's own years: no
    penalty up to one year more, a cap of 75 at two or three more, 55 beyond."""
    return RUBRIC.format(years=years, inflated=years + 1, capped_low=years + 2,
                         capped_high=years + 3, band_above=years + 4)


def calibration(path=None):
    """The candidate's worked examples, or "" when they have written none.
    HTML comments in the file are notes for the person editing it, not the model."""
    path = Path(path or EXAMPLES_PATH)
    if not path.exists():
        return ""
    text = re.sub(r"<!--.*?-->", "", path.read_text(), flags=re.S).strip()
    return f"\n{text}\n" if text else ""


SCORE_SCHEMA = {
    "type": "object",
    "properties": {
        "score": {"type": "integer"},
        "verdict": {"type": "string"},
        "matches": {"type": "array", "items": {"type": "string"}},
        "gaps": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["score", "verdict", "matches", "gaps"],
    "additionalProperties": False,
}

MAX_JD_CHARS = 20_000
JSON_RE = re.compile(r"\{.*\}", re.S)


FEEDBACK_HEADER = """
THE CANDIDATE'S RECENT CALLS ON YOUR EARLIER SCORES
These are roles the candidate read and then personally approved or skipped. Treat them as
evidence of their actual taste and weigh borderline cases the same way. The sample is small,
so do not overfit to any single company, city, or title pattern in it.
"""


def feedback_block(examples):
    if not examples:
        return ""
    lines = [f"{row['status']}: {row['company']} — {row['title']}" for row in examples]
    return FEEDBACK_HEADER + "\n".join(lines) + "\n"


def current_profile():
    """The candidate profile, projected from the master resume (PILOT_RESUME).

    There is deliberately no fallback. A hand-written static profile used to
    stand in when the resume could not be read, which scored every job as if
    for the one engineer it described - silently, whoever was running the
    pilot. A run that cannot read the resume stops instead.
    """
    from . import profile

    return profile.load()


def system_blocks(examples=()):
    years = applicant.total_years(applicant.settings())
    if years is None:
        raise applicant.ApplicantError("applicant.yaml: work.total_years is needed to score jobs")
    return [{
        "type": "text",
        "text": current_profile() + rubric(years) + calibration() + feedback_block(examples),
        "cache_control": {"type": "ephemeral"},
    }]


def request_kwargs(model, jd_text, examples=()):
    return {
        "model": model,
        "max_tokens": 1024,
        "system": system_blocks(examples),
        "messages": [{"role": "user", "content": (jd_text or "")[:MAX_JD_CHARS]}],
        "output_config": {
            "effort": "low",
            "format": {"type": "json_schema", "schema": SCORE_SCHEMA},
        },
    }


def build_client():
    provider = os.getenv("PILOT_PROVIDER", "anthropic").lower()
    if provider == "anthropic":
        from anthropic import Anthropic

        return Anthropic(), os.getenv("PILOT_MODEL", "claude-sonnet-5-5")

    from anthropic import AnthropicFoundry

    key = os.environ["AZURE_ANTHROPIC_API_KEY"]
    endpoint = os.environ["AZURE_ANTHROPIC_ENDPOINT"]
    try:
        client = AnthropicFoundry(api_key=key, base_url=endpoint)
    except TypeError:
        client = AnthropicFoundry(api_key=key, resource=endpoint)
    return client, os.environ["AZURE_ANTHROPIC_DEPLOYMENT"]


def parse_response(text):
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        match = JSON_RE.search(text or "")
        if not match:
            raise ValueError(f"no json in response: {str(text)[:200]!r}")
        data = json.loads(match.group(0))
    return {
        "score": max(0, min(100, int(data.get("score", 0)))),
        "verdict": str(data.get("verdict", "")),
        "matches": [str(x) for x in data.get("matches") or []],
        "gaps": [str(x) for x in data.get("gaps") or []],
    }


# Sonnet 5.5's safety classifiers can decline a request (HTTP 200,
# stop_reason "refusal", no text block). Without a fallback that surfaced as a
# bare StopIteration from `next(...)`. On the direct API, "default" re-runs a
# declined request on a fallback model chosen by refusal category, inside the
# same call. Foundry has no server-side fallbacks, so it keeps the plain call.
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class Refused(RuntimeError):
    pass


def create_message(client, **kwargs):
    if os.getenv("PILOT_PROVIDER", "anthropic").lower() == "anthropic":
        response = client.beta.messages.create(
            betas=[FALLBACK_BETA], fallbacks="default", **kwargs)
    else:
        response = client.messages.create(**kwargs)
    if response.stop_reason == "refusal":
        details = getattr(response, "stop_details", None)
        raise Refused(f"model declined (category: "
                      f"{getattr(details, 'category', None)})")
    return response


def response_text(response):
    for block in response.content:
        if block.type == "text":
            return block.text
    raise ValueError(f"no text in response (stop_reason={response.stop_reason})")


def score_one(client, model, jd_text, examples=()):
    kwargs = request_kwargs(model, jd_text, examples)
    try:
        response = create_message(client, **kwargs)
    except Refused:
        raise
    except Exception as error:
        if "output_config" not in str(error) and "format" not in str(error):
            raise
        kwargs["output_config"] = {"effort": "low"}
        kwargs["messages"][0]["content"] += (
            "\n\nRespond with only a JSON object matching the required fields."
        )
        response = create_message(client, **kwargs)
    return parse_response(response_text(response))


def score_all(conn, rows, log=print):
    from . import db, decisions

    if not rows:
        return 0
    examples = ()
    if os.getenv("PILOT_FEEDBACK", "1") != "0":
        examples = decisions.recent_examples(conn)
    if examples:
        log(f"score: feeding back {len(examples)} recent calls")
        for row in examples:
            log(f"    {row['status']}: {row['company']} — {row['title']}")
    client, model = build_client()

    def run(row):
        try:
            return row["id"], score_one(client, model, row["jd_text"], examples)
        except Exception as error:
            log(f"  score failed for job {row['id']}: {error}")
            return row["id"], None

    scored = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        for job_id, result in pool.map(run, rows):
            if result is None:
                continue
            db.save_score(conn, Score(
                job_id=job_id,
                score=result["score"],
                verdict=result["verdict"],
                matches=result["matches"],
                gaps=result["gaps"],
                model=model,
            ))
            scored += 1
    return scored
