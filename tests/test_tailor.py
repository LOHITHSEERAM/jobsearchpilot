import pytest

from pilot import resume, tailor

SOURCE = '''#set text(size: 10pt)

// ---------- Header ----------
#align(center)[#text[Sai Lohith Seeram]]

#section("Professional Summary")
Senior Software Engineer with *7 years of experience* building distributed systems.

#section("Technical Skills")
*Languages and Frameworks:* Java, Python, Spring Boot \\
*Cloud and Infrastructure:* AWS, Kubernetes, Kafka \\
*AI and LLM:* RAG, MCP, agent orchestration

#section("Work Experience")

#job("Zeta", "Senior Software Engineer", "Hyderabad, India", "Aug 2024 - Present")

#proj("NEO, an AI Agent Orchestration Platform")
- Architected the core orchestration engine managing agent lifecycle
- Integrated *45+ tools* via MCP with A2A support for cross-agent workflows

#proj("FlowSense, a Service Mesh Observability Platform")
- Implemented anomaly detection cutting false positives by *40%*

#job("Tata Consultancy Services (TCS)", "Backend Engineer", "Hyderabad, India", "Jul 2019 - Jul 2022")
- Migrated a monolith to microservices, reducing downtime by *22%*

#section("Education")
*Bachelor of Engineering*
'''


@pytest.fixture
def doc():
    return resume.parse(SOURCE)


@pytest.fixture
def vocab(doc):
    return resume.skill_items(doc)


def test_parse_finds_jobs_projects_and_bullets(doc):
    assert [j["company"] for j in doc["jobs"]] == ["Zeta", "Tata Consultancy Services (TCS)"]
    assert len(resume.projects(doc)) == 2
    assert len(resume.bullets(doc)) == 4


def test_parse_attaches_bullets_directly_to_a_job_without_projects(doc):
    tcs = doc["jobs"][1]
    assert tcs["projects"] == []
    assert len(tcs["bullets"]) == 1


def test_parse_reads_skill_groups_as_items(doc):
    assert doc["skills"][0]["label"] == "Languages and Frameworks"
    assert "Spring Boot" in doc["skills"][0]["items"]


def test_render_round_trips_without_a_plan(doc):
    out = resume.render(resume.apply_plan(doc, {}))
    assert "#job(\"Zeta\"" in out
    assert "Architected the core orchestration engine" in out
    assert "*Bachelor of Engineering*" in out
    assert out.count("- ") >= 4


def test_ids_are_stable_in_document_order(doc):
    assert [b["id"] for b in resume.bullets(doc)] == [1, 2, 3, 4]


def test_bold_spans_must_survive_verbatim(vocab):
    original = "Integrated *45+ tools* via MCP with A2A support"
    assert tailor.check_rephrase(original, "Integrated *45+ tools* over MCP with A2A support", vocab) is None
    assert "lost emphasis" in tailor.check_rephrase(original, "Integrated 45+ tools over MCP with A2A support", vocab)


def test_changed_numbers_are_rejected(vocab):
    original = "Implemented anomaly detection cutting false positives by 40 percent"
    assert "numbers changed" in tailor.check_rephrase(
        original, "Implemented anomaly detection cutting false positives by 45 percent", vocab)


def test_a_bolded_metric_cannot_be_edited_at_all(vocab):
    original = "Implemented anomaly detection cutting false positives by *40%*"
    assert tailor.check_rephrase(
        original, "Implemented anomaly detection cutting false positives by *45%*", vocab)


def test_a_rewrite_that_drifts_too_far_is_rejected(vocab):
    original = "Architected the core orchestration engine managing agent lifecycle"
    assert "too different" in tailor.check_rephrase(
        original, "Owned end to end delivery of a large distributed backend system", vocab)


def test_a_new_technology_is_rejected_even_when_the_jd_wants_it(vocab):
    original = "Architected the core orchestration engine managing agent lifecycle"
    reason = tailor.check_rephrase(
        original, "Architected the Kubernetes orchestration engine managing agent lifecycle", vocab)
    assert reason.startswith("added")
    assert "Kubernetes" in reason


def test_a_technology_already_in_the_bullet_is_fine(vocab):
    original = "Integrated *45+ tools* via MCP with A2A support"
    assert tailor.check_rephrase(original, "Integrated *45+ tools* through MCP, with A2A support", vocab) is None


def test_wholesale_expansion_is_rejected(vocab):
    original = "Migrated a monolith to microservices, reducing downtime by *22%*"
    long = original + " across many teams and services and regions and clusters worldwide"
    assert "length ratio" in tailor.check_rephrase(original, long, vocab)


def test_empty_rephrase_is_rejected(vocab):
    assert tailor.check_rephrase("anything at all here", "", vocab) == "empty"


def test_summary_may_not_invent_figures(doc, vocab):
    reason = tailor.check_summary(doc, "Senior engineer with *12 years of experience*.", vocab)
    assert "invented figures" in reason


def test_summary_may_reuse_figures_from_bullets(doc, vocab):
    assert tailor.check_summary(
        doc, "Senior Software Engineer with *7 years of experience* and *45+ tools* shipped.",
        vocab) is None


def test_summary_may_not_add_a_technology_absent_from_the_resume(doc):
    assert "invented" in tailor.check_summary(doc, "Senior engineer shipping Golang and Terraform systems.")


def test_summary_may_name_a_skill_the_resume_lists(doc):
    assert tailor.check_summary(doc, "Senior engineer working across AWS and Kubernetes.") is None


def test_hyphenated_compounds_of_known_terms_are_allowed(doc):
    assert tailor.check_summary(doc, "Built Kubernetes-based platforms.") is None


def test_a_substring_of_a_known_word_is_not_treated_as_known(doc):
    assert "invented" in tailor.check_summary(doc, "Shipped Rust and Go services.")


def test_singular_of_a_plural_term_in_the_resume_is_known(doc):
    doc["skills"].append({"label": "Extra", "items": ["SLOs and Error Budgets"]})
    assert tailor.check_summary(doc, "Owned SLO attainment across services.") is None


def test_parenthesised_skill_groups_are_not_shredded_on_commas():
    assert resume.split_items("RAG (OpenSearch k-NN, pgvector), agent orchestration (MCP, A2A), LLM evaluation") == [
        "RAG (OpenSearch k-NN, pgvector)",
        "agent orchestration (MCP, A2A)",
        "LLM evaluation",
    ]


def test_rephrase_may_not_invent_a_product_name(doc, vocab):
    corpus = tailor.corpus_of(doc)
    original = "Architected the core orchestration engine managing agent lifecycle"
    assert "invented" in tailor.check_rephrase(
        original, "Architected the LangGraph orchestration engine managing agent lifecycle",
        vocab, corpus)


def test_sanitize_keeps_good_rephrases_and_reverts_bad_ones(doc):
    raw = {
        "summary": "Senior Software Engineer with *7 years of experience* on platforms.",
        "skills_order": ["AI and LLM", "Cloud and Infrastructure"],
        "project_order": [2, 1],
        "bullet_order": [3, 1, 2, 4],
        "drop": [4],
        "rephrase": [
            {"id": 2, "text": "Integrated *45+ tools* over MCP, with A2A support for cross-agent workflows"},
            {"id": 1, "text": "Rebuilt everything using Kubernetes and Kafka at scale"},
        ],
    }
    plan, report = tailor.sanitize(doc, raw)
    assert [c["id"] for c in report["rephrased"]] == [2]
    assert [i for i, _ in report["reverted"]] == [1]
    assert plan["rephrase"][0]["id"] == 2
    assert report["summary"] == "tailored"


def test_report_carries_before_and_after_so_every_edit_is_reviewable(doc):
    _, report = tailor.sanitize(doc, {
        "summary": "", "skills_order": [], "project_order": [], "bullet_order": [],
        "drop": [],
        "rephrase": [{"id": 4, "text": "Migrated a monolith to microservices, cutting downtime by *22%*"}]})
    change = report["rephrased"][0]
    assert change["before"].startswith("Migrated a monolith")
    assert change["after"] != change["before"]


def test_dropping_a_clause_counts_as_too_much_change(doc):
    _, report = tailor.sanitize(doc, {
        "summary": "", "skills_order": [], "project_order": [], "bullet_order": [],
        "drop": [],
        "rephrase": [{"id": 2, "text": "Integrated *45+ tools* through MCP with A2A support"}]})
    assert report["rephrased"] == []
    assert len(report["reverted"]) == 1


def test_sanitize_discards_unknown_ids(doc):
    plan, report = tailor.sanitize(doc, {
        "summary": "", "skills_order": ["Nope"], "project_order": [99],
        "bullet_order": [99], "drop": [99],
        "rephrase": [{"id": 99, "text": "whatever"}]})
    assert plan["project_order"] == []
    assert plan["bullet_order"] == []
    assert plan["drop"] == []
    assert plan["skills_order"] == []
    assert report["reverted"] == [(99, "unknown id")]


def test_sanitize_caps_how_much_can_be_dropped(doc):
    plan, _ = tailor.sanitize(doc, {"summary": "", "skills_order": [],
                                    "project_order": [], "bullet_order": [],
                                    "drop": [1, 2, 3, 4], "rephrase": []})
    assert len(plan["drop"]) <= tailor.MAX_DROP


def test_sanitize_reverts_a_bad_summary_rather_than_shipping_it(doc):
    plan, report = tailor.sanitize(doc, {
        "summary": "Engineer with *20 years of experience*.", "skills_order": [],
        "project_order": [], "bullet_order": [], "drop": [], "rephrase": []})
    assert plan["summary"] is None
    assert report["summary"].startswith("reverted")


def test_apply_plan_reorders_projects_and_bullets(doc):
    plan = {"project_order": [2, 1], "bullet_order": [2, 1], "drop": [],
            "rephrase": [], "summary": None, "skills_order": []}
    out = resume.apply_plan(doc, plan)
    zeta = out["jobs"][0]
    assert zeta["projects"][0]["name"].startswith("FlowSense")
    assert zeta["projects"][1]["bullets"][0]["id"] == 2


def test_apply_plan_drops_bullets_and_empty_projects(doc):
    out = resume.apply_plan(doc, {"drop": [3]})
    names = [p["name"] for p in out["jobs"][0]["projects"]]
    assert not any(n.startswith("FlowSense") for n in names)


def test_apply_plan_never_reorders_jobs(doc):
    out = resume.apply_plan(doc, {"project_order": [2, 1], "bullet_order": [4, 3, 2, 1]})
    assert [j["company"] for j in out["jobs"]] == [j["company"] for j in doc["jobs"]]


def test_apply_plan_substitutes_rephrased_text(doc):
    out = resume.apply_plan(doc, {"rephrase": [{"id": 1, "text": "Rewritten bullet"}]})
    assert out["jobs"][0]["projects"][0]["bullets"][0]["text"] == "Rewritten bullet"


def test_apply_plan_reorders_skill_groups_without_adding(doc):
    out = resume.apply_plan(doc, {"skills_order": ["AI and LLM"]})
    assert out["skills"][0]["label"] == "AI and LLM"
    assert len(out["skills"]) == len(doc["skills"])


def test_request_kwargs_caches_the_resume_and_sends_the_jd(doc):
    kwargs = tailor.request_kwargs("m", doc, {
        "title": "Senior SWE", "company": "Tekion", "location": "Bengaluru",
        "jd_text": "LLM gateway and MCP"})
    assert kwargs["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "[1]" in kwargs["system"][0]["text"]
    assert "LLM gateway and MCP" in kwargs["messages"][0]["content"]
    assert kwargs["output_config"]["format"]["type"] == "json_schema"
