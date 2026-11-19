"""Everything about drafting that can be tested without a network.

The parts worth testing here are the ones that bite in production: models
fence their SQL despite being told not to, add a sentence of preamble, and
occasionally return an error payload that looks like a success.
"""

import threading

import pytest

from app.generate import (
    GeminiGenerator,
    ModelError,
    ScriptedGenerator,
    available_models,
    build_prompt,
    extract_sql,
)


# --- pulling SQL out of whatever came back ---------------------------------


def test_plain_sql_passes_through():
    assert extract_sql("select 1") == "select 1"


def test_a_fence_is_stripped():
    assert extract_sql("```sql\nselect 1\n```") == "select 1"


def test_an_unlabelled_fence_is_stripped():
    assert extract_sql("```\nselect 1\n```") == "select 1"


def test_preamble_is_dropped():
    text = "Sure! Here is the query you asked for:\n\nselect count(*) from sales.orders"
    assert extract_sql(text) == "select count(*) from sales.orders"


def test_a_cte_is_recognised_as_the_start_of_a_query():
    text = "with paid as (select 1) select * from paid"
    assert extract_sql(text) == text


def test_a_trailing_semicolon_goes():
    # The guard treats trailing semicolons as a stacked-statement risk, so it
    # is cheaper to drop one here than to fail a good candidate.
    assert extract_sql("select 1;") == "select 1"


def test_a_refusal_is_not_sql():
    assert extract_sql("CANNOT") is None
    assert extract_sql("cannot") is None


def test_prose_with_no_query_is_not_sql():
    assert extract_sql("I am not able to answer that question.") is None


def test_empty_is_not_sql():
    assert extract_sql("") is None
    assert extract_sql("   ") is None


# --- the prompt ------------------------------------------------------------


def test_the_prompt_carries_both_the_schema_and_the_definitions():
    prompt = build_prompt(
        "how much did we make?",
        catalog_text="TABLE sales.orders",
        semantic_text="revenue = sum(payments.net_amount)",
    )
    assert "TABLE sales.orders" in prompt
    assert "revenue = sum(payments.net_amount)" in prompt
    assert "how much did we make?" in prompt
    assert "SELECT only" in prompt


# --- the gemini generator, with the network replaced ----------------------


def reply(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


def test_five_independent_requests_are_made():
    seen = []
    lock = threading.Lock()

    def transport(url, payload):
        with lock:
            seen.append(payload["generationConfig"]["temperature"])
        return reply("select 1")

    gen = GeminiGenerator(
        catalog_text="x", semantic_text="y", temperature=0.8, transport=transport
    )
    drafts = gen.draft("q", 5)

    assert len(seen) == 5  # five calls, not one call asking for five candidates
    assert all(t == 0.8 for t in seen)
    assert len(drafts) == 5
    assert all(d.sql == "select 1" for d in drafts)


def test_the_model_name_lands_in_the_url():
    seen = {}

    def transport(url, payload):
        seen["url"] = url
        return reply("select 1")

    GeminiGenerator(catalog_text="x", semantic_text="y", model="some-model", transport=transport).draft("q", 1)
    assert "/models/some-model:generateContent" in seen["url"]


def test_one_failing_request_does_not_break_the_others():
    calls = {"n": 0}

    def transport(url, payload):
        calls["n"] += 1
        if calls["n"] == 2:
            raise ModelError("HTTP 429: rate limited")
        return reply("select 1")

    drafts = GeminiGenerator(catalog_text="x", semantic_text="y", transport=transport).draft("q", 3)
    assert sum(1 for d in drafts if d.sql) == 2
    assert any("429" in (d.error or "") for d in drafts)


def test_a_response_with_no_text_is_an_error_not_a_crash():
    drafts = GeminiGenerator(
        catalog_text="x",
        semantic_text="y",
        transport=lambda url, payload: {"promptFeedback": {"blockReason": "SAFETY"}},
    ).draft("q", 1)
    assert drafts[0].sql is None
    assert "no text in response" in drafts[0].error


def test_a_declining_model_is_recorded_as_a_decline():
    drafts = GeminiGenerator(
        catalog_text="x",
        semantic_text="y",
        transport=lambda url, payload: reply("CANNOT"),
    ).draft("q", 1)
    assert drafts[0].sql is None
    assert drafts[0].error == "model declined to answer"


def test_available_models_lists_only_what_can_generate():
    data = {
        "models": [
            {"name": "models/good", "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/embed-only", "supportedGenerationMethods": ["embedContent"]},
        ]
    }
    assert available_models(transport=lambda url, payload: data) == ["good"]


# --- the offline generator -------------------------------------------------


def test_the_scripted_generator_returns_what_it_was_given():
    gen = ScriptedGenerator(script={"q": ["select 1", "select 2"]})
    drafts = gen.draft("q")
    assert [d.sql for d in drafts] == ["select 1", "select 2"]
    assert gen.asked == ["q"]


def test_the_scripted_generator_falls_back_for_unknown_questions():
    gen = ScriptedGenerator(script={}, fallback=["select 0"])
    assert [d.sql for d in gen.draft("anything")] == ["select 0"]
