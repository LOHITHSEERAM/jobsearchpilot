import pytest

from pilot import scorer


def test_system_prefix_is_one_cached_block():
    blocks = scorer.system_blocks()
    assert len(blocks) == 1
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}


def test_system_prefix_clears_the_2048_token_cache_minimum():
    text = scorer.system_blocks()[0]["text"]
    assert len(text) > 8200, (
        f"prefix is {len(text)} chars; keep it well above every model's cache minimum (2048 tokens on Opus 4.7, 512 on Sonnet 5.5) "
        "or prompt caching silently will not engage"
    )


def test_profile_states_seven_years_not_six():
    """The profile is now generated from the resume, so this asserts the claim
    rather than one spelling of it. Six years would under-sell him against the
    years thresholds in the rubric below."""
    text = scorer.system_blocks()[0]["text"].lower()
    assert "seven years" in text or "7 years" in text
    assert "six years" not in text and "6 years" not in text


def test_rubric_caps_scores_by_years_gap():
    text = scorer.system_blocks()[0]["text"]
    assert "8 years or fewer: no penalty" in text
    assert "cap the final score at 75" in text
    assert "cap the final score at 55" in text


def test_rubric_forbids_inventing_a_years_requirement():
    text = scorer.system_blocks()[0]["text"]
    assert "states no minimum, do not guess" in text


def test_examples_demonstrate_the_ceiling_in_both_directions():
    text = scorer.system_blocks()[0]["text"]
    assert '"score": 91' in text
    assert '"asks 12+ years"' in text
    assert '"asks 10+ years"' in text


def test_system_prefix_contains_profile_rubric_and_examples():
    text = scorer.system_blocks()[0]["text"]
    for marker in ["Kubernetes", "Kafka", "Hyderabad", "Bengaluru", "0-100", "EXAMPLE"]:
        assert marker in text, marker


def test_parse_response_reads_clean_json():
    payload = '{"score": 88, "verdict": "strong", "matches": ["Kafka"], "gaps": []}'
    assert scorer.parse_response(payload)["score"] == 88


def test_parse_response_recovers_json_from_surrounding_prose():
    payload = 'Here you go:\n```json\n{"score": 70, "verdict": "ok", "matches": [], "gaps": []}\n```'
    assert scorer.parse_response(payload)["score"] == 70


def test_parse_response_clamps_out_of_range_scores():
    assert scorer.parse_response('{"score": 140, "verdict": "x"}')["score"] == 100
    assert scorer.parse_response('{"score": -5, "verdict": "x"}')["score"] == 0


def test_parse_response_defaults_missing_lists():
    result = scorer.parse_response('{"score": 50, "verdict": "x"}')
    assert result["matches"] == []
    assert result["gaps"] == []


def test_parse_response_raises_on_unparseable_text():
    with pytest.raises(ValueError):
        scorer.parse_response("no json here at all")


def test_request_kwargs_omit_parameters_that_400_on_opus_4_7():
    kwargs = scorer.request_kwargs("model-x", "a job description")
    for banned in ("temperature", "top_p", "top_k", "thinking"):
        assert banned not in kwargs, banned
    assert kwargs["output_config"]["effort"] == "low"
    assert kwargs["output_config"]["format"]["type"] == "json_schema"


def test_request_kwargs_truncates_very_long_descriptions():
    kwargs = scorer.request_kwargs("model-x", "x" * 100_000)
    assert len(kwargs["messages"][0]["content"]) <= 20_000


CALLS = [
    {"company": "Tekion", "title": "Senior SWE, AI Platform", "status": "approved"},
    {"company": "eBay", "title": "MTS-1 Fullstack", "status": "skipped"},
]


def test_feedback_block_is_empty_without_decisions():
    assert scorer.feedback_block([]) == ""


def test_feedback_block_labels_recent_calls():
    block = scorer.feedback_block(CALLS)
    assert "approved: Tekion" in block
    assert "skipped: eBay" in block


def test_feedback_block_warns_against_overfitting():
    assert "overfit" in scorer.feedback_block(CALLS).lower()


def test_feedback_rides_inside_the_single_cached_prefix():
    blocks = scorer.system_blocks(CALLS)
    assert len(blocks) == 1
    assert blocks[0]["cache_control"] == {"type": "ephemeral"}
    assert "Tekion" in blocks[0]["text"]


def test_prefix_carries_no_feedback_header_when_there_are_no_decisions():
    assert "RECENT CALLS" not in scorer.system_blocks()[0]["text"]


def test_feedback_only_grows_the_prefix():
    assert len(scorer.system_blocks(CALLS)[0]["text"]) > \
        len(scorer.system_blocks()[0]["text"])


def test_request_kwargs_threads_examples_through():
    kwargs = scorer.request_kwargs("model-x", "jd", CALLS)
    assert "Tekion" in kwargs["system"][0]["text"]


# --- provider routing and refusals ------------------------------------------

from types import SimpleNamespace as NS


class _Messages:
    def __init__(self, response):
        self.response, self.calls = response, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


def _client(response):
    plain, beta = _Messages(response), _Messages(response)
    return NS(messages=plain, beta=NS(messages=beta)), plain, beta


def _ok(text='{"score": 80}'):
    return NS(stop_reason="end_turn", content=[NS(type="text", text=text)])


def test_direct_api_sends_server_side_fallbacks(monkeypatch):
    monkeypatch.setenv("PILOT_PROVIDER", "anthropic")
    client, plain, beta = _client(_ok())
    scorer.create_message(client, model="claude-sonnet-5-5", max_tokens=10, messages=[])
    assert not plain.calls and len(beta.calls) == 1
    assert beta.calls[0]["fallbacks"] == "default"
    assert scorer.FALLBACK_BETA in beta.calls[0]["betas"]


def test_foundry_keeps_the_plain_call(monkeypatch):
    """Foundry has no server-side fallbacks; sending the field would 400."""
    monkeypatch.setenv("PILOT_PROVIDER", "azure")
    client, plain, beta = _client(_ok())
    scorer.create_message(client, model="x", max_tokens=10, messages=[])
    assert len(plain.calls) == 1 and not beta.calls
    assert "fallbacks" not in plain.calls[0]


def test_a_refusal_raises_a_named_error_not_stopiteration(monkeypatch):
    """A declined request has no text block; next(...) used to raise a bare
    StopIteration that read like a code bug."""
    monkeypatch.setenv("PILOT_PROVIDER", "anthropic")
    refused = NS(stop_reason="refusal", content=[],
                 stop_details=NS(category="cyber"))
    client, _, _ = _client(refused)
    with pytest.raises(scorer.Refused, match="cyber"):
        scorer.create_message(client, model="m", max_tokens=1, messages=[])


def test_default_direct_model_is_sonnet_5_5(monkeypatch):
    monkeypatch.setenv("PILOT_PROVIDER", "anthropic")
    monkeypatch.delenv("PILOT_MODEL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert scorer.build_client()[1] == "claude-sonnet-5-5"
