from pathlib import Path

from pilot import roletypes


def job(title, jd=""):
    return {"title": title, "jd_text": jd}


def test_a_title_naming_the_work_decides():
    assert roletypes.for_job(job("Senior AI Engineer")) == "ai"
    assert roletypes.for_job(job("Software Engineer, GenAI")) == "ai"
    assert roletypes.for_job(job("Senior Software Engineer, Platform")) == "platform"
    assert roletypes.for_job(job("SDE 3, Observability")) == "platform"
    assert roletypes.for_job(job("Senior Backend Engineer")) == "backend"
    assert roletypes.for_job(job("Senior Software Engineer - Payments")) == "backend"


def test_an_explicit_backend_title_is_not_overridden_by_ai_words_in_the_jd():
    jd = "We use LLMs, RAG, embeddings, vector search and evals across the product."
    assert roletypes.for_job(job("Senior Backend Engineer", jd)) == "backend"


def test_a_generic_title_with_an_llm_heavy_description_is_an_ai_role():
    jd = ("Build LLM agents with tool calling over MCP, retrieval-augmented generation "
          "with embeddings and a vector database, and evals for every prompt change.")
    assert roletypes.for_job(job("Senior Software Engineer", jd)) == "ai"


def test_company_boilerplate_about_ai_does_not_make_a_backend_role_an_ai_role():
    jd = ("We are an AI-first fintech. Build Java and Spring Boot services on Kafka and "
          "PostgreSQL. Experience with LLMs is a plus. Prompt resolution of incidents.")
    assert roletypes.for_job(job("Senior Software Engineer", jd)) == "backend"


def test_a_generic_title_with_a_platform_description_is_a_platform_role():
    jd = ("Join the platform team building our internal platform: Kubernetes operators, "
          "CRDs, observability and self-service tooling for 400 engineers.")
    assert roletypes.for_job(job("Software Engineer III", jd)) == "platform"


def test_a_description_that_names_the_role_decides_a_generic_title():
    """Sarvam's Samvaad posting, 2026-12-01: an AI company and an agents team,
    but the body asks for a Backend Engineer."""
    jd = ("Sarvam is building Sovereign AI. We are looking for a skilled Backend Engineer "
          "to join our Conversational Agents team, building our Generative AI dialogue "
          "platform with LLMs, RAG, embeddings and evals.")
    assert roletypes.for_job(job("Software Development Engineer 3, Samvaad", jd)) == "backend"
    assert roletypes.for_job(job("Engineer II", "We are hiring an AI engineer.")) == "ai"


def test_kubernetes_and_ci_cd_infrastructure_work_is_a_platform_role():
    """Akamai, 2026-12-01: a generic title over a deployment platform."""
    jd = ("Build our deployment platform hosting 300+ apps: containerization with Docker, "
          "Kubernetes cluster troubleshooting, CI/CD pipelines on Jenkins and GitOps.")
    assert roletypes.for_job(job("Senior Software Engineer", jd)) == "platform"


def test_plurals_are_not_counted_twice():
    assert roletypes._distinct(roletypes.AI_JD_RE, "LLM and LLMs and evals, eval") == \
        {"llm", "eval"}


def test_every_type_names_a_focus_and_a_share_that_leaves_room_for_the_rest():
    for key in roletypes.ROLE_TYPES:
        kind, share = roletypes.focus(key)
        assert kind in roletypes.KINDS
        assert 0.5 <= share <= 0.75, key
    assert roletypes.focus("ai") == ("ai", 0.55)


def test_a_type_is_shaped_like_a_posting_and_named_like_the_master():
    posting = roletypes.as_job("ai")
    assert posting["jd_text"] and posting["title"] == "Senior AI Platform Engineer"
    assert roletypes.for_job(posting) == "ai"
    source = Path("/x/Sai_Lohith_Seeram_Resume.typ")
    assert roletypes.stem("platform", source) == "Sai_Lohith_Seeram_Resume_Platform"
    for key in roletypes.ROLE_TYPES:
        assert roletypes.for_job(roletypes.as_job(key)) == key
