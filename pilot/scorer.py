import json
import os
import re
from concurrent.futures import ThreadPoolExecutor

from .models import Score

PROFILE = """
You are ranking job descriptions for one specific engineer. Here is his profile.

Sai Lohith Seeram, Senior Software Engineer, based in Hyderabad, India.
Seven years of experience: he started in July 2019 and has been working continuously
since. He is currently serving notice and actively interviewing.

EXPERIENCE
- Zeta, Senior Software Engineer, Aug 2024 to present. Built an AI-powered flow
  diagnosis platform: automated root-cause analysis over metrics, traces and logs;
  intelligent trace sampling that cut volume by 80 percent; parallel data fetching
  that improved diagnosis response times 5x. Built NEO, a multi-modal AI agent
  orchestration platform: core orchestration engine managing agent lifecycle,
  reasoning and tool execution; WebSocket streaming for real-time reasoning at
  sub-100ms latency; 45+ tools integrated over MCP with A2A protocol support;
  hybrid RAG over OpenSearch k-NN and pgvector that cut hallucinations 40 percent;
  35 percent cost savings through prompt routing to lighter models. Building
  FlowSense, a service mesh observability platform: adaptive anomaly detection with
  a multi-strategy ensemble (z-score, seasonal STL, rate-of-change), automatic
  service topology discovery from Jaeger traces, blast-radius calculation via
  reverse BFS over the topology graph, multi-window SLO burn-rate engine with error
  budget policies, and capacity forecasting with Prophet.
- Altimetrik working with PayPal, Software Development Engineer, Jul 2022 to Aug 2024.
  Built Jeeves, a Kubernetes-native operational automation platform turning manual
  runbooks into executable Jupyter notebooks for zero-touch alert auto-resolution.
  CRD-based cookbook lifecycle management with Helm charts and virtual environment
  provisioning via Kubernetes operators. Execution engine integrating JFrog
  Artifactory with isolated Python virtualenvs, cell-by-cell notebook execution with
  HTML snapshots, and OpenSearch observability for audit trails. Fault-tolerant queue
  using PostgreSQL pessimistic row-level locking for concurrent processing, with
  PCI/non-PCI zone segregation and configurable retry strategies. Also built a
  multi-region health aggregation system: parallel processing across 10+ regions
  cutting aggregation cycle time 70 percent, 80 percent memory reduction through
  per-space processing, direct Prometheus pushgateway publishing, and a resilient
  network layer with retry interceptors.
- Tata Consultancy Services, Backend Engineer, Jul 2019 to Jul 2022. Migrated a
  monolithic Java application to microservices, cutting deployment downtime 22
  percent. Introduced Kafka for event-driven architecture. Optimized Elasticsearch
  queries with custom tokenizers and relevance tuning. Built a fraud investigation
  platform with Spring Batch pipelines and an enterprise PDF generation system
  handling 2000+ page regulatory documents, moving LaTeX to Typst for 18x faster
  compilation, and redesigning S3 key schemas with partitioned prefixes for 10x
  throughput. Built job monitoring and SLA tracking for 20K+ scheduled jobs with
  Redis and Prometheus.

SKILLS
Languages and frameworks: Java, Python, C++, Spring Boot, Spring Batch, FastAPI,
Playwright.
Databases and storage: PostgreSQL, Elasticsearch, Redis, TimescaleDB, AWS Neptune.
Cloud and infrastructure: AWS, Kubernetes, Docker, Helm, Kafka, Prometheus, Jaeger,
Grafana.
AI and ML: RAG, MCP, UTCP, A2A, agentic harnesses.
Concepts: distributed systems, event-driven architecture, stream processing, LSM
storage, observability, SLOs.

EDUCATION
BE Computer Science, Gandhi Institute of Engineering and Technology, 2019, 8.3 CGPA.

WHAT HE IS LOOKING FOR
Senior or staff backend, platform, or infrastructure roles at product companies in
Hyderabad or Bengaluru, or India-remote. Strong preference for engineering-led
product companies over IT services and staffing firms. Domains that fit especially
well: fintech and payments, developer tooling, observability and infrastructure, and
AI or agent infrastructure.
"""

RUBRIC = """
TASK
You will be given one job description. Score how well it fits the engineer above on a
0-100 scale, then justify it in one sentence.

WEIGHTS
30 points, backend and platform depth. Does the role involve distributed systems,
real scale, data pipelines, infrastructure, or platform ownership? Or is it CRUD
work behind a framework? Reward evidence of scale, concurrency, reliability
engineering, and system design ownership.
25 points, stack overlap. Java or Spring, Python or FastAPI, Kubernetes, Kafka,
PostgreSQL, Elasticsearch, Redis, AWS, Prometheus, Grafana, Jaeger. Partial credit
for adjacent stacks he could pick up quickly, such as Go or gRPC. Do not reward a
JD that merely lists technologies in a keyword dump.
20 points, seniority fit. The scope should match seven years of experience: senior or
staff individual contributor with real ownership. Penalize roles that are too junior,
and penalize people-management roles, since he wants to stay hands-on.

YEARS OF EXPERIENCE, A HARD CONSTRAINT
He has seven years. Read the job description for a stated minimum and apply this
ceiling to the final score. The ceiling overrides everything else: a perfect stack and
domain match still cannot exceed it.
Asks for 8 years or fewer: no penalty at all. Asking for 8 is normal inflation in the
Indian market and he is a credible candidate for it. Do not mention it as a gap.
Asks for 9 or 10 years: cap the final score at 75, and say "asks N+ years" in gaps.
Asks for 11 or more years: cap the final score at 55, and say "asks N+ years" in gaps.
These roles are a different seniority band and are not worth his time.
If the job description states no minimum, do not guess or infer one from the title.
Judge seniority from the described scope instead and do not apply any ceiling.
15 points, domain adjacency. Fintech and payments, observability and monitoring,
developer tooling and internal platforms, AI or agent infrastructure. These match
his direct experience.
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

EXAMPLES = """
EXAMPLE 1
Job description: Senior Backend Engineer, Payments Infrastructure, Bengaluru. Own
the ledger service processing 40,000 transactions per second. Design idempotent
settlement flows across regions. Java, Spring Boot, Kafka, PostgreSQL, Kubernetes.
You will own reliability targets and participate in on-call for the payments core.
Expected output:
{"score": 94, "verdict": "Direct hit: payments infrastructure at real scale on his exact stack, with senior ownership.", "matches": ["Kafka at scale", "Java and Spring", "fintech payments", "service ownership"], "gaps": []}

EXAMPLE 2
Job description: Software Engineer II, Bengaluru. Join our fast-paced team building
web applications. Experience with Java, Kafka, Kubernetes, React, MongoDB, Angular,
Jenkins, and Docker required. Work on exciting projects for global clients across
banking and retail domains. Immediate joiners preferred.
Expected output:
{"score": 28, "verdict": "Keyword-dump JD with client-project framing and no scale or ownership signal.", "matches": ["Java listed", "Kubernetes listed"], "gaps": ["no scale signal", "services-style role", "frontend mixed in", "no ownership described"]}

EXAMPLE 3
Job description: Staff Software Engineer, Observability Platform, Hyderabad. Build
the metrics and tracing pipeline ingesting 2 million spans per second. Design
sampling strategies, own the query layer, and drive SLO tooling across engineering.
Go and Python. Prometheus, Jaeger, ClickHouse.
Expected output:
{"score": 90, "verdict": "Observability at scale in Hyderabad, matching his platform depth despite a Go-first stack.", "matches": ["observability platform", "tracing at scale", "SLO tooling", "staff-level scope"], "gaps": ["Go-first team"]}

EXAMPLE 4
Job description: Engineering Manager, Backend, Bengaluru. Lead a team of eight
engineers. Own hiring, performance reviews, and delivery for the core platform.
Expected output:
{"score": 22, "verdict": "People-management role; he wants to stay a hands-on senior individual contributor.", "matches": ["backend platform", "Bengaluru location"], "gaps": ["management not IC", "no hands-on coding"]}

EXAMPLE 5
Job description: Senior Software Engineer, Bengaluru. Build internal developer
tooling and CI systems used by 400 engineers. Python and Go. Kubernetes operators,
Helm, ArgoCD. You will own the build platform end to end.
Expected output:
{"score": 84, "verdict": "Developer tooling and Kubernetes operators map closely to his Jeeves platform work.", "matches": ["developer tooling", "Kubernetes operators", "platform ownership", "Python"], "gaps": ["Go-first team"]}

EXAMPLE 6
Job description: Senior Data Engineer, Bengaluru. Build and own streaming pipelines
processing 500 GB per day with Kafka, Flink, and Spark. Design the schema registry
and own data quality SLAs across twelve downstream consumers. Java and Scala.
Expected output:
{"score": 79, "verdict": "Real streaming scale and clear ownership, though data engineering sits adjacent to his backend focus.", "matches": ["Kafka at scale", "stream processing", "Java", "SLA ownership"], "gaps": ["data engineering focus", "Scala unfamiliar"]}

EXAMPLE 7
Job description: Senior Software Engineer, Hyderabad. Maintain and enhance internal
web portals for our enterprise clients. Spring Boot, MySQL, jQuery. Coordinate with
onshore teams and provide production support on rotation.
Expected output:
{"score": 25, "verdict": "Maintenance and support work on internal portals with an offshore delivery framing.", "matches": ["Spring Boot", "Hyderabad location"], "gaps": ["no scale signal", "support-heavy role", "services delivery model", "legacy frontend stack"]}

EXAMPLE 8
Job description: Staff Software Engineer, Backend, Bengaluru. 12+ years of experience
required. Own the distributed storage layer serving 3 million queries per second.
Java, Kafka, Kubernetes, PostgreSQL. Drive architecture across four teams.
Expected output:
{"score": 55, "verdict": "Excellent technical match but the 12-year requirement puts it a full band above him.", "matches": ["Kafka at scale", "Java and Kubernetes", "distributed storage", "real scale signal"], "gaps": ["asks 12+ years"]}

EXAMPLE 9
Job description: Senior Backend Engineer, Bengaluru. 8+ years building distributed
backend systems. Own the payments ledger at 20,000 transactions per second. Java,
Spring Boot, Kafka, PostgreSQL, AWS.
Expected output:
{"score": 91, "verdict": "Payments platform at real scale on his exact stack; the 8-year ask is well within range.", "matches": ["Kafka at scale", "Java and Spring", "fintech payments", "ledger ownership"], "gaps": []}

EXAMPLE 10
Job description: Senior Software Engineer, Hyderabad. 10+ years of backend experience.
Build and own internal APIs for the risk platform. Java, Spring Boot, PostgreSQL.
Expected output:
{"score": 72, "verdict": "Solid backend ownership on his stack, but the 10-year requirement caps how strong the fit is.", "matches": ["Java and Spring", "backend ownership", "Hyderabad location"], "gaps": ["asks 10+ years", "limited scale detail"]}
"""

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
HIS RECENT CALLS ON YOUR EARLIER SCORES
These are roles he read and then personally approved or skipped. Treat them as evidence
of his actual taste and weigh borderline cases the same way. The sample is small, so do
not overfit to any single company, city, or title pattern in it.
"""


def feedback_block(examples):
    if not examples:
        return ""
    lines = [f"{row['status']}: {row['company']} — {row['title']}" for row in examples]
    return FEEDBACK_HEADER + "\n".join(lines) + "\n"


def current_profile():
    """The candidate profile, projected from the master resume.

    Falls back to the static PROFILE below only if the resume cannot be read, so
    a missing PILOT_RESUME degrades to stale-but-working rather than crashing a
    scoring run. The fallback is known to be out of date - see pilot/profile.py.
    """
    try:
        from . import profile

        return profile.load()
    except Exception:
        return PROFILE


def system_blocks(examples=()):
    return [{
        "type": "text",
        "text": current_profile() + RUBRIC + EXAMPLES + feedback_block(examples),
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
    provider = os.getenv("PILOT_PROVIDER", "azure").lower()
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
    if os.getenv("PILOT_PROVIDER", "azure").lower() == "anthropic":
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
