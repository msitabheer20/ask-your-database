"""The whole pipeline, end to end, with scripted candidates.

Scripting the candidates is the point: it fixes what the model "said" so the
test is about the machinery around it -- guard, execute, fingerprint, vote,
serialise -- rather than about whether a model happened to be having a good
day. The model is the one part of this system that cannot be unit tested, so
everything else is.
"""

from decimal import Decimal

import psycopg
import pytest

from app.ask import Asker, jsonable
from app.config import settings
from app.generate import Draft, ScriptedGenerator
from app.vote import Policy, Refusal


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")

QUESTION = "how much revenue did we make?"

RIGHT = [
    """select sum(p.net_amount) as revenue from sales.payments p
       join sales.orders o on o.order_id = p.order_id where o.status <> 'void'""",
    """select (select sum(net_amount) from sales.payments
       where order_id in (select order_id from sales.orders where status <> 'void')) as revenue""",
    """select sum(p.net_amount) as revenue from sales.payments p where exists
       (select 1 from sales.orders o where o.order_id = p.order_id and o.status <> 'void')""",
]

# Trips the declared fan-out hazard: payments joined through order_items.
INFLATED = """select sum(p.net_amount) as revenue from sales.payments p
   join sales.orders o on o.order_id = p.order_id
   join sales.order_items i on i.order_id = o.order_id where o.status <> 'void'"""

# Disagrees legitimately rather than hazardously: gross is before processor
# fees, net is after. Both are defensible readings of "revenue", which is
# exactly the kind of disagreement the vote is supposed to surface.
GROSS = """select sum(p.gross_amount) as revenue from sales.payments p
   join sales.orders o on o.order_id = p.order_id where o.status <> 'void'"""


def asker(sqls, **kw):
    return Asker(ScriptedGenerator(script={QUESTION: sqls}), **kw)


# --- json conversion -------------------------------------------------------


def test_money_survives_as_a_string_not_a_float():
    # 0.1 + 0.2 territory: a total must not change on the way out.
    assert jsonable(Decimal("91650755.41")) == "91650755.41"


def test_dates_become_iso_strings():
    import datetime as dt

    assert jsonable(dt.date(2026, 9, 30)) == "2026-09-30"


# --- answering -------------------------------------------------------------


def test_a_verified_question_is_answered_with_its_trail():
    answer = asker(RIGHT).ask(QUESTION)
    assert answer.answered
    assert answer.confidence == 1.0
    assert answer.drafted == 3
    assert answer.ran == 3
    assert answer.distinct_queries == 3
    assert answer.columns == ["revenue"]
    assert answer.rows == [["91650755.41"]]
    assert answer.rivals == []
    assert answer.problems == []
    assert answer.elapsed_ms > 0


def test_the_losing_answer_is_reported_alongside_the_winner():
    answer = asker(RIGHT + [GROSS]).ask(QUESTION)
    assert answer.answered
    assert answer.confidence == pytest.approx(0.75)
    assert len(answer.rivals) == 1
    rival = answer.rivals[0]
    assert rival.votes == 1
    assert rival.first_row != answer.rows[0]  # gross is bigger than net
    assert "gross_amount" in rival.sql


def test_a_split_vote_refuses_but_still_shows_what_it_would_have_said():
    answer = asker(RIGHT[:1] + [GROSS]).ask(QUESTION)
    assert not answer.answered
    assert "split decision" in answer.reason
    assert answer.rows == []  # no number is handed over
    assert answer.sql is not None  # but the query is, so the call can be judged


def test_a_candidate_the_guard_rejects_shows_up_as_a_problem():
    answer = asker(RIGHT + ["drop table sales.orders"]).ask(QUESTION)
    assert answer.answered
    assert answer.drafted == 4
    assert answer.ran == 3
    assert any("only SELECT is allowed" in p for p in answer.problems)


def test_bare_table_names_are_qualified_rather_than_rejected():
    # Models write "orders" constantly. The guard knows the schema, so this is
    # a fixable slip, not a failed candidate.
    sqls = [
        "select count(*) as n from orders",
        "select count(order_id) as n from orders",
        "select count(1) as n from sales.orders",
    ]
    answer = asker(sqls).ask(QUESTION)
    assert answer.answered
    assert answer.ran == 3
    assert answer.rows == [[20000]]


def test_a_model_that_declines_produces_a_refusal_not_a_crash():
    class Declines:
        def draft(self, question, n=None):
            return [Draft(sql=None, error="model declined to answer") for _ in range(3)]

    answer = Asker(Declines()).ask(QUESTION)
    assert not answer.answered
    assert answer.reason == "the model did not produce a usable query"
    assert len(answer.problems) == 3


def test_an_empty_question_is_refused_without_calling_the_model():
    gen = ScriptedGenerator(script={})
    answer = Asker(gen).ask("   ")
    assert not answer.answered
    assert answer.reason == "no question asked"
    assert gen.asked == []  # nothing was spent


def test_the_policy_is_honoured():
    # Same candidates, stricter bar: 3 of 4 passes at 60% and fails at 80%.
    candidates = RIGHT + [GROSS]
    assert asker(candidates).ask(QUESTION).answered
    strict = asker(candidates, policy=Policy(threshold=0.8)).ask(QUESTION)
    assert not strict.answered
    assert "below the 80% bar" in strict.reason


def test_the_schema_is_read_once_not_once_per_question():
    a = asker(RIGHT)
    first = a.catalog
    a.ask(QUESTION)
    a.ask(QUESTION)
    assert a.catalog is first


# --- declared hazards are enforced, not just described ---------------------


def test_a_fanout_candidate_is_thrown_out_before_it_can_vote():
    answer = asker(RIGHT + [INFLATED]).ask(QUESTION)
    assert answer.answered
    assert answer.ran == 3  # four drafted, the hazardous one never ran
    assert answer.confidence == 1.0
    assert any("order_items" in p and p.startswith("hazard:") for p in answer.problems)


def test_a_unanimous_fanout_is_refused_with_the_hazard_as_the_reason():
    """The measured failure this exists for.

    Asked for revenue by category, the model writes the fan-out join every
    time. Three genuinely different queries, one shared mistake, unanimous
    agreement, a number three times too large -- and voting cannot see it,
    because voting only measures whether candidates disagree.
    """
    answer = asker([INFLATED, INFLATED.replace("i.order_id = o.order_id", "i.order_id = p.order_id")]).ask(QUESTION)
    assert not answer.answered
    assert "order_items, payments" in answer.reason
    assert "multiplies every payment" in answer.reason


def test_the_declared_fix_is_not_punished():
    """Aggregating one side first mentions both tables and is correct."""
    fixed = """select sum(x.amt) as revenue from
                 (select o.order_id, sum(p.net_amount) as amt
                    from sales.payments p
                    join sales.orders o on o.order_id = p.order_id
                   where o.status <> 'void' group by o.order_id) x
                 join sales.order_items i on i.order_id = x.order_id"""
    answer = asker(RIGHT + [fixed]).ask(QUESTION)
    assert answer.ran == 4  # not rejected
    assert not any(p.startswith("hazard:") for p in answer.problems)


def test_the_default_policy_comes_from_settings(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "confidence_threshold", 0.9)
    monkeypatch.setattr(settings, "strict", True)
    policy = Asker(ScriptedGenerator(script={})).policy
    assert policy.threshold == 0.9
    assert policy.refuse_unverified is True



# --- questions that are refused before a model is asked --------------------


def test_a_vague_ranking_never_reaches_the_model():
    """Cheapest possible refusal: no model call, no query, no round trip.

    Worth asserting rather than assuming -- the candidates would answer this
    question, agree with each other, and look right while doing it.
    """
    gen = ScriptedGenerator(script={}, fallback=RIGHT)
    answer = Asker(gen).ask("who is our best customer?")
    assert not answer.answered
    assert gen.asked == []
    assert answer.drafted == 0
    assert "ranked by which measure" in answer.reason
    assert answer.clarify.term == "best"


def test_naming_the_measure_lets_the_same_shape_of_question_through():
    gen = ScriptedGenerator(script={}, fallback=RIGHT)
    Asker(gen).ask("which customer brought in the most revenue?")
    assert gen.asked == ["which customer brought in the most revenue?"]


def test_the_clarity_check_can_be_turned_off_for_measurement(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "clarify", False)
    gen = ScriptedGenerator(script={}, fallback=RIGHT)
    Asker(gen).ask("who is our best customer?")
    assert gen.asked == ["who is our best customer?"]


# --- the refusal code travels with the answer ------------------------------


def test_an_answered_question_carries_no_refusal_code():
    answer = asker(RIGHT).ask(QUESTION)
    assert answer.answered
    assert answer.refusal == ""


def test_a_clarification_is_coded_as_one():
    answer = Asker(ScriptedGenerator(script={}, fallback=RIGHT)).ask("who is our best customer?")
    assert answer.refusal == Refusal.NEEDS_CLARIFICATION


def test_an_empty_question_is_coded_rather_than_lumped_in_with_failures():
    answer = Asker(ScriptedGenerator(script={})).ask("   ")
    assert answer.refusal == Refusal.NO_QUESTION


def test_a_model_that_drafts_nothing_usable_is_its_own_class():
    answer = Asker(ScriptedGenerator(script={QUESTION: []})).ask(QUESTION)
    assert not answer.answered
    assert answer.refusal == Refusal.NO_DRAFT


def test_a_hazard_refusal_keeps_the_hazard_code_from_the_vote():
    answer = asker([INFLATED] * 3).ask(QUESTION)
    assert not answer.answered
    assert answer.refusal == Refusal.HAZARD
