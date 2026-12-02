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


def test_apply_plan_reorders_projects_and_keeps_each_lead_first(doc):
    """A project's first bullet carries its name in the sent resume, so a model
    ranking a sibling above it reorders nothing: a sibling printed first would
    sit under no name."""
    plan = {"project_order": [2, 1], "bullet_order": [2, 1], "drop": [],
            "rephrase": [], "summary": None, "skills_order": []}
    out = resume.apply_plan(doc, plan)
    zeta = out["jobs"][0]
    assert zeta["projects"][0]["name"].startswith("FlowSense")
    assert [b["id"] for b in zeta["projects"][1]["bullets"]] == [1, 2]


LONG = '''#let kind(..k) = none
#section("Professional Summary")
Engineer with *7 years* of experience.

#section("Technical Skills")
*Languages:* Java, Python

#section("Work Experience")

#job("Zeta", "Senior Software Engineer", "Aug 2024 - Aug 2026", "Hyderabad")

- Mentored engineers through design reviews
#note("Zeta: context", "Card processing (PCI) is why \\"zones\\" exist.",
  "A second item, with (parentheses) inside the string",
)

#project("NEO", "internal AI agent orchestration platform")
- Architected the agent orchestration engine across *45+* tools #kind("ai", "platform")
- Cut inference cost *35%* with a complexity classifier #kind("ai")
- Built an agent evaluation harness replaying historical incidents #kind("AI")
#note("NEO: deep dive", "Interview-only text that must never ship")

#project("Health Aggregation", "multi-region SLI pipeline")
- Cut peak memory *80%* with streaming per-tenant aggregation #kind("backend", "platform")

#section("Education")
B.E.
'''


@pytest.fixture
def long_doc():
    return resume.parse(LONG)


def test_kind_tags_are_read_and_cut_from_the_bullet_text(long_doc):
    neo = long_doc["jobs"][0]["projects"][0]
    assert [b["kinds"] for b in neo["bullets"]] == [("ai", "platform"), ("ai",), ("ai",)]
    assert all("#kind" not in b["text"] for b in resume.bullets(long_doc))
    assert neo["bullets"][0]["text"].endswith("across *45+* tools")
    assert long_doc["jobs"][0]["bullets"][0]["kinds"] == ()


def test_notes_never_reach_the_parsed_resume_or_the_corpus(long_doc):
    """Notes hold interview prep: a 'what you would say' answer that reached
    the corpus would let the tailor pass a claim the candidate never made."""
    assert [b["text"] for b in long_doc["jobs"][0]["bullets"]] == [
        "Mentored engineers through design reviews"]
    everything = tailor.corpus_of(long_doc) + resume.render(long_doc)
    assert "Interview-only" not in everything and "#note" not in everything
    assert "zones" not in everything and "parentheses" not in everything


def test_job_bullets_come_before_projects_and_render_after_them(long_doc):
    zeta = long_doc["jobs"][0]
    assert [p["name"] for p in zeta["projects"]] == ["NEO", "Health Aggregation"]
    out = resume.render(long_doc)
    assert out.index("Architected the agent") < out.index("Mentored engineers")


def test_render_puts_project_names_inline_and_never_writes_project_lines(long_doc):
    out = resume.render(long_doc)
    assert "#project(" not in out.split('#section("Professional Summary")')[1]
    assert ("- *NEO* (internal AI agent orchestration platform): Architected the agent"
            in out)
    assert "- Cut inference cost *35%*" in out


def test_apply_plan_keeps_the_lead_whenever_a_sibling_survives(long_doc):
    out = resume.apply_plan(long_doc, {"drop": [2], "bullet_order": [4, 3, 2]})
    neo = out["jobs"][0]["projects"][0]
    assert [b["id"] for b in neo["bullets"]] == [2, 4, 3]
    assert neo["bullets"][1]["kinds"] == ("ai",)


def test_keep_whole_glues_capitals_and_boxes_hyphens_and_slashes():
    text = "Architected a Java/Spring Boot service across *10+ regions*; per-region retries"
    out = resume.keep_whole(text)
    assert "#box[a Java/Spring Boot]" in out
    assert "#box[per-region]" in out
    assert "*10+ regions*;" in out and "#box[*10+" not in out


def test_keep_whole_changes_where_lines_break_and_nothing_else():
    """Unboxed, the output is the input; and no box ever splits an emphasis
    span, which would leave unbalanced markup."""
    import re
    for text in ["Cut deep-page p99 from about *2.1s* to *90ms* on (created_at, id)",
                 "*NEO* (internal AI agent platform): Architected the engine",
                 "Kept model output off the write path: the LLM can only select",
                 "streaming over WebSocket at *sub-100ms* first-token latency"]:
        out = resume.keep_whole(text)
        boxes = re.findall(r"#box\[([^\]]*)\]", out)
        assert boxes, text
        assert re.sub(r"#box\[([^\]]*)\]", r"\1", out) == text
        assert all(box.count("*") % 2 == 0 for box in boxes), boxes


def test_keep_whole_leaves_unusual_markup_alone():
    for text in ['See #link("https://x.dev")[x.dev] for more', "an * unpaired star"]:
        assert resume.keep_whole(text) == text


def test_summary_must_stay_short_enough_to_read_in_seconds(doc):
    long_one = "Engineer building agent orchestration with RAG and MCP. " * 12
    assert tailor.check_summary(doc, long_one).startswith("too long (96 words")


def test_the_model_is_told_which_jobs_are_capped_and_the_bullet_budget(doc):
    from datetime import date
    from pilot import fit
    month = date.today().strftime("%b %Y")             # a job started this month
    fresh = resume.parse(SOURCE.replace("Aug 2024 - Present", f"{month} - Present"))
    text = tailor.system_blocks(fresh)[0]["text"]
    assert "JOB Zeta (held 0 months: only its 3 best-ranked bullets print)" in text
    assert f"Only about {fit.MAX_BULLETS} bullets print" in text
    assert "{max_bullets}" not in text
    assert "best-ranked bullets print)" not in tailor.system_blocks(doc)[0]["text"]


def test_summary_may_not_claim_usage_no_bullet_states(doc):
    reason = tailor.check_summary(doc, "Built NEO with *45+ tools* that teams use daily.")
    assert reason == "unsupported claim daily"


def test_summary_may_not_borrow_a_capability_from_the_jd(doc):
    jd = "Build self-service tooling and multi-tenant platforms."
    summary = "Senior engineer building self-service tooling for agent orchestration."
    assert tailor.check_summary(doc, summary, jd=jd) == \
        "borrowed from the job description: self-service"
    assert tailor.check_summary(doc, summary) is None        # no JD, nothing to compare


GRADED = SOURCE.replace('"Senior Software Engineer", "Hyderabad, India"',
                        '"Senior Software Engineer (AVP grade)", "Hyderabad, India"')


def test_summary_may_not_retitle_him():
    """Sarvam tailoring, 2026-12-01: "Senior backend engineer (AVP grade) at
    Kotak Mahindra Bank". Background checks compare titles."""
    graded = resume.parse(GRADED)
    assert tailor.check_summary(graded, "Senior backend engineer (AVP grade) at Zeta, "
                                        "building agent orchestration.") == \
        "retitled: Senior backend engineer (AVP grade)"
    assert tailor.check_summary(graded, "Senior Software Engineer (AVP grade) at Zeta, "
                                        "building agent orchestration.") is None
    reason = tailor.check_summary(graded, "Worked as a staff engineer at Zeta.")
    assert reason.startswith("retitled:") and reason.endswith("staff engineer at Zeta")
    assert tailor.check_summary(graded, "Backend Engineer at Tata Consultancy Services "
                                        "(TCS), building microservices.") is None


def _fake_client(*replies):
    import types

    class Messages:
        calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return types.SimpleNamespace(stop_reason="end_turn", content=[
                types.SimpleNamespace(type="text", text=replies[len(self.calls) - 1])])

    return types.SimpleNamespace(messages=Messages())


def _plan(summary):
    import json
    return json.dumps({"summary": summary, "skills_order": [], "project_order": [],
                       "bullet_order": [], "drop": [], "rephrase": []})


def test_a_rejected_summary_is_retried_once_with_the_reason(doc, monkeypatch):
    monkeypatch.setenv("PILOT_PROVIDER", "azure")
    client = _fake_client(_plan("Engineer whose agents teams use daily."),
                          '{"summary": "Engineer building agent orchestration with RAG."}')
    plan, report = tailor.plan_for(client, "m", doc, {"title": "AI Engineer", "company": "X",
                                                     "jd_text": "agents"}, role="ai")
    assert plan["summary"] == "Engineer building agent orchestration with RAG."
    assert report["summary"] == "tailored on retry (first draft: unsupported claim daily)"
    retry = client.messages.calls[1]
    assert "rejected (unsupported claim daily)" in retry["messages"][0]["content"]
    assert retry["system"] == client.messages.calls[0]["system"]      # cached prompt reused


def test_a_summary_that_fails_twice_falls_back_to_the_master_cut_short(doc, monkeypatch):
    monkeypatch.setenv("PILOT_PROVIDER", "azure")
    client = _fake_client(_plan("Engineer with *20 years*."), '{"summary": "Used daily."}')
    plan, report = tailor.plan_for(client, "m", doc, {"title": "t", "company": "c"})
    assert plan["summary"] == doc["summary"]          # one short sentence already
    assert report["summary"].startswith("reverted: invented figures")
    assert "retry reverted: unsupported claim daily" in report["summary"]
    assert "sent the master's own summary cut to 11 words" in report["summary"]


def test_the_master_summary_is_cut_at_a_sentence_end():
    text = ("Senior Software Engineer at Kotak with *7 years* of experience. "
            "Architected multi-region services. Mentors engineers and leads reviews.")
    assert resume.short_summary(text, 13) == \
        "Senior Software Engineer at Kotak with *7 years* of experience. " \
        "Architected multi-region services."
    assert resume.short_summary(text, 3).startswith("Senior Software Engineer")
    assert resume.short_summary(text, 100) == text


def test_a_trailing_comma_does_not_make_a_real_figure_look_invented(doc):
    assert tailor.numbers("cut p99, then 2,000 pages.") == ["2,000", "99"]


def test_postgres_is_known_when_the_resume_says_postgresql():
    graded = resume.parse(SOURCE.replace("*Languages and Frameworks:* Java,",
                                         "*Languages and Frameworks:* PostgreSQL, Java,"))
    assert tailor.check_summary(graded, "Builds services on Postgres and Kafka.") is None


def test_a_good_summary_costs_no_second_call(doc, monkeypatch):
    monkeypatch.setenv("PILOT_PROVIDER", "azure")
    client = _fake_client(_plan("Engineer building agent orchestration."))
    tailor.plan_for(client, "m", doc, {"title": "t", "company": "c"})
    assert len(client.messages.calls) == 1


def test_request_kwargs_states_the_role_focus(doc):
    kwargs = tailor.request_kwargs("m", doc, {"title": "AI Engineer", "company": "X",
                                              "jd_text": "agents"}, role="ai")
    content = kwargs["messages"][0]["content"]
    assert "ROLE FOCUS: AI and LLM engineering" in content and "55%" in content
    assert "ROLE FOCUS" not in tailor.request_kwargs("m", doc, {
        "title": "t", "company": "c"})["messages"][0]["content"]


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
