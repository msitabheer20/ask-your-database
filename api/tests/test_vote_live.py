"""Voting against the real warehouse.

The synthetic tests in test_vote.py check the policy. These check that the
policy does the right thing when the disagreement is a real one: the fan-out
trap, where joining payments through order_items multiplies every payment by
the number of lines on its order and produces a number that is three times too
large with no error and no warning.
"""

import psycopg
import pytest

from app.config import settings
from app.vote import Policy, verify


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")

# The same question written three ways: a join, a subquery, and an EXISTS.
# Nothing about the text is shared beyond the column names.
RIGHT = [
    """select sum(p.net_amount) from sales.payments p
       join sales.orders o on o.order_id = p.order_id
       where o.status <> 'void'""",
    """select (select sum(net_amount) from sales.payments
       where order_id in (select order_id from sales.orders where status <> 'void'))""",
    """select sum(p.net_amount) from sales.payments p
       where exists (select 1 from sales.orders o
                     where o.order_id = p.order_id and o.status <> 'void')""",
]

# Same intent, but joined through order_items, so each payment is counted once
# per line on its order.
INFLATED = [
    """select sum(p.net_amount) from sales.payments p
       join sales.orders o on o.order_id = p.order_id
       join sales.order_items i on i.order_id = o.order_id
       where o.status <> 'void'""",
    """select sum(p.net_amount) from sales.payments p
       join sales.order_items i on i.order_id = p.order_id
       join sales.orders o on o.order_id = p.order_id
       where o.status <> 'void'""",
]


def test_queries_that_mean_the_same_thing_agree():
    verdict = verify(RIGHT)
    assert verdict.answered
    assert verdict.confidence == 1.0
    assert verdict.distinct_queries == 3
    assert len(verdict.clusters) == 1


def test_the_fanout_trap_is_a_different_answer():
    verdict = verify(RIGHT + INFLATED[:1])
    assert verdict.answered  # 3 of 4, the inflated one is outvoted
    assert len(verdict.clusters) == 2
    right, wrong = verdict.clusters
    assert right.result.rows[0][0] != wrong.result.rows[0][0]


def test_an_even_split_between_right_and_inflated_refuses():
    verdict = verify(RIGHT[:2] + INFLATED)
    assert not verdict.answered
    assert "split decision" in verdict.reason


def test_a_wrong_majority_is_answered_and_that_is_the_known_limit():
    """Voting measures agreement, not truth.

    If the generator is systematically drawn to the fan-out join, the majority
    is wrong and the system will confidently report a number three times too
    large. Agreement cannot detect a shared mistake. This is why the semantic
    layer declares the hazard separately and why the compiler refuses the join
    outright -- voting is one layer, not the whole defence.
    """
    verdict = verify(INFLATED + RIGHT[:1])
    assert verdict.answered
    assert verdict.confidence == pytest.approx(2 / 3)
    inflated_total = verdict.result.rows[0][0]
    correct = verify(RIGHT).result.rows[0][0]
    assert inflated_total > correct * 2


def test_a_candidate_the_guard_rejects_simply_does_not_vote():
    verdict = verify(RIGHT + ["drop table sales.orders"])
    assert verdict.answered
    assert verdict.voters == 3
    assert len(verdict.failures) == 1


def test_everything_broken_refuses_rather_than_guessing():
    verdict = verify(["select nope from sales.orders", "select also_nope from sales.orders"])
    assert not verdict.answered
    assert verdict.voters == 0


def test_explain_reads_like_an_audit_trail(capsys):
    verdict = verify(RIGHT + INFLATED)
    text = verdict.explain()
    assert "5 candidates drafted" in text
    assert "5 ran" in text
    assert text.count("agreed on") == 2
