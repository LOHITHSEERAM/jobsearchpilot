"""Role types: the master cut to two pages for a KIND of role, not one posting.

`pilot resume --types` writes one resume per type into resumes/types/. They
serve two purposes:

  * portals that hold a single resume (Naukri, Instahyre, LinkedIn) need a
    file uploaded by hand, and the long master is never that file;
  * when per-job tailoring is unavailable (no model credit), an application
    attaches the type that matches its title instead of a generic cut.

Each type is tailored exactly like a real posting, with the same
anti-fabrication checks, against the description below. The descriptions use
the vocabulary real postings of that kind use, because exact JD terms are what
LLM screeners respond to; they cannot add a claim the master does not make.

Every posting is also given a type (for_job), and the type's `focus` and
`share` decide the mix on its two pages: about `share` of the bullets are
that kind of work (each master bullet says what it is with #kind), the rest
the strongest of everything else. An AI role leads with AI work but still
carries architecture and backend; see pilot/fit.py mix().
"""

import re

ROLE_TYPES = {
    "backend": {
        "label": "Backend",
        "focus": "backend",
        "share": 0.7,
        "title": "Senior Backend Engineer",
        "jd": (
            "Senior Backend Engineer, 5-8 years, at a product company or bank in India. "
            "Design, build and run high-throughput backend services in Java and Spring Boot: "
            "microservices and REST APIs, event-driven systems on Kafka, PostgreSQL and SQL "
            "data modelling, Redis caching, and distributed systems problems such as "
            "concurrency, transactions, idempotency, at-least-once delivery, distributed "
            "locking and backpressure. Own services in production: debug incidents, tune "
            "latency and memory, fix JVM issues, add observability, take on-call. Payments, "
            "banking or fintech experience is a strong plus, as are high availability, "
            "multi-region design, system design and architecture, design and code reviews, "
            "and mentoring engineers. Bonus: Kubernetes, AWS, CI/CD."),
    },
    "platform": {
        "label": "Platform",
        "focus": "platform",
        "share": 0.6,
        "title": "Senior Software Engineer, Platform",
        "jd": (
            "Senior Software Engineer on the platform team, 5-8 years, at a product company "
            "in India, building the internal platforms other engineers run on. Build "
            "Kubernetes-native services, operators and CRDs, workflow and execution engines, "
            "multi-region services, and the observability stack: metrics, tracing with "
            "OpenTelemetry and Jaeger, Prometheus-compatible time series, SLIs and SLOs, "
            "alerting and anomaly detection. This is software engineering, not ticket "
            "operations: write Java, Go or Python, design for high availability, fault "
            "tolerance and scale, automate incident response, and improve developer "
            "productivity with self-service tooling. Helm, GitOps, CI/CD, PostgreSQL, Kafka "
            "and production on-call ownership expected; mentoring and design reviews are "
            "part of the role."),
    },
    "ai": {
        "label": "AI",
        "focus": "ai",
        "share": 0.55,
        "title": "Senior AI Platform Engineer",
        "jd": (
            "Senior AI Engineer / AI Platform Engineer, 5-8 years, at a product company in "
            "India, building production LLM and agent systems. Build agent orchestration and "
            "tool calling (MCP, A2A, multi-agent workflows), retrieval-augmented generation "
            "with vector and hybrid search, context engineering and prompt caching, model "
            "routing for cost and latency, evaluation harnesses (LLM-as-judge, regression "
            "gates), guardrails and human approval for agent actions, and LLM observability "
            "(tracing, token and cost tracking). Strong backend fundamentals required: Python "
            "and Java services, streaming APIs over WebSockets, Kubernetes, reliability and "
            "durable execution. Shipping AI features real users depend on, and making model "
            "output safe to act on, matters more than research."),
    },
}

KINDS = tuple(ROLE_TYPES)

AI_RE = re.compile(r"\b(ai|ml|llm|llms|genai|gen ai|agents?|agentic|machine learning|"
                   r"applied scientist|inference)\b", re.I)
PLATFORM_RE = re.compile(r"\b(platform|infrastructure|infra|observability|"
                         r"developer productivity|engineering productivity|devtools|"
                         r"developer experience)\b", re.I)
BACKEND_RE = re.compile(r"\b(backend|back[- ]end|java|server[- ]side|api|payments?)\b", re.I)

# A generic title ("Senior Software Engineer", "SDE 3", "MTS") says nothing, so
# the description decides. These are AI ENGINEERING terms: a backend posting at
# a company that merely calls itself AI-first names one or two of them in its
# boilerplate, while an LLM or agent role names many. Counted once each.
AI_JD_RE = re.compile(
    r"\b(llms?|large language models?|generative ai|genai|gen ai|rag|retrieval[- ]augmented|"
    r"agentic|ai agents?|llm agents?|prompt engineering|prompt caching|embeddings?|"
    r"vector (?:search|databases?|db|stores?)|fine[- ]tun(?:e|ed|ing)|langchain|langgraph|"
    r"llamaindex|mcp|model context protocol|evals?|llm-as-a?-?judge|openai|anthropic|"
    r"hugging ?face|transformers?|guardrails|model routing|inference)\b", re.I)
AI_JD_TERMS = 4
PLATFORM_JD_RE = re.compile(
    r"\b(platform team|internal platforms?|developer platform|platform engineering|"
    r"deployment platform|infrastructure platform|cloud infrastructure|kubernetes|"
    r"containeri[sz]ation|kubernetes operators?|crds?|control plane|observability|sre|"
    r"site reliability|developer productivity|internal tooling|self-service|service mesh|"
    r"git ?ops|ci/cd pipelines?)\b", re.I)
PLATFORM_JD_TERMS = 3
# "We are looking for a skilled Backend Engineer to join our Conversational
# Agents team" (Sarvam, 2026-12-01): the body names the role even when the
# title does not, and outranks any count of the domain's buzzwords.
STATED_RE = re.compile(
    r"\b(?:looking for|hiring|seeking|join(?: us)? as|as) an? (?:[\w-]+ ){0,3}?"
    r"(backend|back-end|platform|infrastructure|site reliability|ai|ml|machine learning|"
    r"llm|genai) (?:software )?(?:engineer|developer)\b", re.I)
STATED_KIND = {"backend": "backend", "back-end": "backend", "platform": "platform",
               "infrastructure": "platform", "site reliability": "platform"}


def _distinct(pattern, text):
    """Distinct matches, case, spacing and a plural s folded ("LLMs" = "llm")."""
    found = set()
    for match in pattern.findall(text or ""):
        term = re.sub(r"[\s-]+", " ", match.lower())
        found.add(term[:-1] if len(term) > 3 and term.endswith("s") else term)
    return found


def for_job(job):
    """The type whose resume best fits a posting.

    The title decides when it names a kind of work. A generic title falls to
    the description: a sentence naming the role ("looking for a Backend
    Engineer") decides; otherwise four or more distinct AI engineering terms
    make it an AI role, three platform terms a platform role, anything else
    backend.
    """
    title = job.get("title") or ""
    if AI_RE.search(title):
        return "ai"
    if PLATFORM_RE.search(title):
        return "platform"
    if BACKEND_RE.search(title):
        return "backend"
    jd = job.get("jd_text") or ""
    stated = STATED_RE.search(jd)
    if stated:
        return STATED_KIND.get(stated.group(1).lower(), "ai")
    if len(_distinct(AI_JD_RE, jd)) >= AI_JD_TERMS:
        return "ai"
    if len(_distinct(PLATFORM_JD_RE, jd)) >= PLATFORM_JD_TERMS:
        return "platform"
    return "backend"


def focus(key):
    """(kind of work that leads, share of the page it gets) for a role type."""
    spec = ROLE_TYPES[key]
    return spec["focus"], spec["share"]


def stem(key, source):
    """File stem for a type, e.g. Sai_Lohith_Seeram_Resume_Backend. Recruiters
    see this name on portals, so it is the master's name, not 'backend.pdf'."""
    return f'{source.stem}_{ROLE_TYPES[key]["label"]}'


def folder(root):
    return root / "resumes" / "types"


def pdf_path(root, key, source):
    return folder(root) / f"{stem(key, source)}.pdf"


def as_job(key):
    """A role type in the shape tailor.plan_for expects of a posting."""
    spec = ROLE_TYPES[key]
    return {"id": f"type-{key}", "company": "a product company in India",
            "title": spec["title"], "location": "Bangalore, India", "jd_text": spec["jd"]}
