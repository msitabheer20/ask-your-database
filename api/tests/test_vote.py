"""The policy is the product, so it is tested on its own.

Candidates are built by hand here rather than drafted by a model: the question
these tests answer is "given this pattern of agreement, do we show a number?",
which has nothing to do with where the SQL came from.
"""

import pytest

from app.execute import ExecutionError, QueryResult
from app.vote import Candidate, Policy, decide, verify


def fake(fingerprint, *, sql="select 1", rows=((1,),)):
    """A candidate that already ran and produced the given fingerprint."""
    return Candidate(
        sql=sql,
        checked_sql=sql,
        result=QueryResult(columns=["n"], rows=list(rows), cost=1.0, elapsed_ms=1.0),
        fingerprint=fingerprint,
    )


def varied(fingerprint, i, rows=((1,),)):
    """Same, but each candidate is a textually different query."""
    return fake(fingerprint, sql=f"select {i}", rows=rows)


# --- the happy path ---------------------------------------------------------


def test_unanimous_agreement_answers():
    verdict = decide([varied("aaa", i) for i in range(5)])
    assert verdict.answered
    assert verdict.confidence == 1.0


def test_clear_majority_answers():
    candidates = [varied("aaa", i) for i in range(4)] + [varied("bbb", 9)]
    verdict = decide(candidates)
    assert verdict.answered
    assert verdict.confidence == pytest.approx(0.8)
    assert verdict.winner.fingerprint == "aaa"


def test_the_winner_is_the_shortest_query_in_its_cluster():
    long = fake("aaa", sql="select 1 from a join b on a.id = b.id")
    longer = fake("aaa", sql="select 1 from a join b on a.id = b.id join c on c.id = b.id")
    short = fake("aaa", sql="select 1 from a")
    verdict = decide([long, longer, short])
    assert verdict.sql == "select 1 from a"


# --- refusals --------------------------------------------------------------


def test_no_majority_refuses():
    candidates = [varied("aaa", 1), varied("aaa", 2), varied("bbb", 3), varied("ccc", 4), varied("ddd", 5)]
    verdict = decide(candidates)
    assert not verdict.answered
    assert "40%" in verdict.reason


def test_an_even_split_refuses_even_when_it_clears_the_bar():
    # 2 vs 2 is 50%, so a lenient threshold would wave it through. A tie is
    # never an answer regardless of the threshold.
    candidates = [varied("aaa", 1), varied("aaa", 2), varied("bbb", 3), varied("bbb", 4)]
    verdict = decide(candidates, policy=Policy(threshold=0.4))
    assert not verdict.answered
    assert "split decision" in verdict.reason


def test_a_single_survivor_refuses():
    candidates = [varied("aaa", 1), Candidate(sql="x", error="rejected: nope")]
    verdict = decide(candidates)
    assert not verdict.answered
    assert "nothing to check the answer against" in verdict.reason


def test_everything_failing_refuses():
    candidates = [Candidate(sql="x", error="rejected: nope") for _ in range(3)]
    verdict = decide(candidates)
    assert not verdict.answered
    assert verdict.winner is None
    assert len(verdict.failures) == 3


# --- the two traps ---------------------------------------------------------


def test_identical_queries_are_answered_but_not_verified():
    # Five copies of one query agree perfectly and prove nothing. That makes
    # the answer unconfirmed, not wrong: trivial questions converge on the one
    # obvious query, and refusing those would gut the easy half of the job.
    verdict = decide([fake("aaa") for _ in range(5)])
    assert verdict.answered
    assert not verdict.verified
    assert "not independently confirmed" in verdict.reason
    assert verdict.confidence == 1.0  # the number is real, the evidence is not


def test_strict_mode_refuses_an_unverified_answer():
    verdict = decide([fake("aaa") for _ in range(5)], policy=Policy(refuse_unverified=True))
    assert not verdict.answered
    assert "nothing independently confirms it" in verdict.reason


def test_diverse_agreement_is_verified():
    verdict = decide([varied("aaa", i) for i in range(3)])
    assert verdict.answered
    assert verdict.verified
    assert verdict.reason == ""


def test_diversity_checking_can_be_switched_off_deliberately():
    verdict = decide([fake("aaa") for _ in range(5)], policy=Policy(require_diversity=False))
    assert verdict.answered
    assert verdict.verified  # nothing is ever marked unverified in this mode


def test_an_empty_winner_needs_everyone_to_agree():
    candidates = [varied("empty", i, rows=()) for i in range(4)] + [varied("bbb", 9)]
    verdict = decide(candidates)
    assert not verdict.answered
    assert "empty result" in verdict.reason


def test_an_empty_result_is_fine_if_nothing_disagrees():
    verdict = decide([varied("empty", i, rows=()) for i in range(5)])
    assert verdict.answered


# --- the pipeline ----------------------------------------------------------


def test_verify_runs_candidates_through_the_guard():
    def runner(sql):
        return QueryResult(columns=["n"], rows=[(1,)], cost=1.0, elapsed_ms=1.0)

    verdict = verify(
        ["select count(*) from sales.orders", "delete from sales.orders"],
        runner=runner,
        policy=Policy(min_voters=1, require_diversity=False),
    )
    assert any("only SELECT is allowed, got DELETE" in f for f in verdict.failures)


def test_a_failing_candidate_does_not_sink_the_vote():
    def runner(sql):
        if "sales.bad" in sql:
            raise ExecutionError('relation "sales.bad" does not exist')
        return QueryResult(columns=["n"], rows=[(7,)], cost=1.0, elapsed_ms=1.0)

    verdict = verify(
        [
            "select 1 from sales.orders",
            "select 2 from sales.orders",
            "select 3 from sales.orders",
            "select 4 from sales.bad",
        ],
        runner=runner,
    )
    assert verdict.answered
    assert verdict.voters == 3
    assert verdict.confidence == 1.0  # measured over what ran, not what was drafted


def test_explain_mentions_the_decision():
    verdict = decide([varied("aaa", i) for i in range(3)])
    text = verdict.explain()
    assert "3 candidates drafted" in text
    assert "3 genuinely different queries" in text
    assert "confidence 100%" in text
