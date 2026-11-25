"""The pre-draft check on questions that rank without saying by what.

These are the questions voting cannot protect: every candidate has to invent a
meaning for "best", and when they invent the same one the system reports a
confident number for a question nobody actually asked. So the tests here are
mostly about discrimination -- the check has to fire on the vague question and
stay silent on the specific one, because a layer that refuses too much is just
a slower way of being useless.
"""

import pytest

from app.clarify import Clarification, clarification_for
from app.semantic import SemanticError, SemanticLayer, load, names_phrase

LAYER = load()


# --- whole-word matching ---------------------------------------------------


def test_a_phrase_is_not_found_inside_a_longer_word():
    # "sales" is a synonym of revenue and would otherwise be found in
    # "salespeople", which says nothing about which measure is wanted.
    assert not names_phrase("which salespeople did best?", "sales")
    assert names_phrase("what were sales last year?", "sales")


def test_matching_ignores_case_and_spacing():
    assert names_phrase("What  was   BOOKED   VALUE?", "booked value")


def test_punctuation_does_not_hide_a_term():
    assert names_phrase("who is best?", "best")


# --- what counts as naming a measure ---------------------------------------


def test_a_metric_synonym_counts_as_naming_the_measure():
    assert "revenue" in LAYER.mentions_metrics("show me turnover by region")


def test_a_dimension_does_not_count_as_naming_a_measure():
    # The thing being ranked is not the measure it is ranked by. This is the
    # whole reason "best customer" is ambiguous.
    assert LAYER.mentions_metrics("who is our best customer?") == []


def test_an_underscored_metric_name_is_matched_as_words():
    assert "booked_value" in LAYER.mentions_metrics("booked value in July")


# --- the check itself ------------------------------------------------------


@pytest.mark.parametrize(
    "question",
    [
        "who is our best customer?",
        "name our most valuable buyer",
        "which product sells the most?",
        "what is our worst region?",
        "how are we doing this quarter?",
        "how is our performance?",
    ],
)
def test_a_ranking_without_a_measure_is_sent_back(question):
    assert clarification_for(question, LAYER) is not None


@pytest.mark.parametrize(
    "question",
    [
        # Names the measure, so the superlative is harmless.
        "which region had the highest revenue?",
        "which rep had the most orders?",
        "what was our best month by booked value?",
        # No ranking word at all.
        "how much revenue did we make in Q3 2026?",
        "how many orders do we have",
        "what is the size of our order book?",
        "break takings down geographically",
        "what does a typical order come to?",
    ],
)
def test_a_specific_question_goes_through(question):
    assert clarification_for(question, LAYER) is None


def test_the_longest_matching_term_is_the_one_reported():
    # Both "most" and "most valuable" are declared. Reporting "most" would
    # make the explanation point at the wrong half of the phrase.
    needed = clarification_for("name our most valuable buyer", LAYER)
    assert needed.term == "most valuable"


def test_the_refusal_names_the_measures_on_offer():
    needed = clarification_for("who is our best customer?", LAYER)
    assert "revenue" in str(needed)
    assert "booked value" in str(needed)
    assert "best" in str(needed)


def test_a_clarification_with_nothing_on_offer_still_reads():
    assert str(Clarification(term="best", asks="by what?")) == "'best' by what?"


# --- the declaration has to stay honest ------------------------------------


def _layer(**kw) -> dict:
    base = {
        "version": 1,
        "metrics": {
            "revenue": {
                "label": "Revenue",
                "description": "money in",
                "sql": "sum(payments.net_amount)",
                "synonyms": ["turnover"],
            }
        },
        "dimensions": {},
    }
    return {**base, **kw}


def test_a_term_cannot_be_both_ambiguous_and_a_synonym():
    # If "turnover" both named a measure and failed to name one, the two
    # checks would contradict each other and whichever ran first would win.
    doc = _layer(ambiguous=[{"terms": ["turnover"], "asks": "which?"}])
    with pytest.raises(SemanticError, match="cannot be both"):
        SemanticLayer(**doc).check_self_consistency()


def test_an_ambiguous_entry_cannot_offer_an_undefined_metric():
    doc = _layer(ambiguous=[{"terms": ["best"], "asks": "which?", "offer": ["margin"]}])
    with pytest.raises(SemanticError, match="not a metric"):
        SemanticLayer(**doc).check_self_consistency()


def test_an_ambiguous_entry_needs_at_least_one_term():
    doc = _layer(ambiguous=[{"terms": [], "asks": "which?"}])
    with pytest.raises(SemanticError, match="no terms"):
        SemanticLayer(**doc).check_self_consistency()


def test_the_shipped_layer_declares_the_superlatives():
    terms = {t for entry in LAYER.ambiguous for t in entry.terms}
    assert {"best", "worst", "most valuable"} <= terms
