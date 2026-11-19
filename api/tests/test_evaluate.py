import psycopg
import pytest

from app.config import settings
from app.evaluate import EVAL_DIR, Question, Report, load_questions, run_suite, score
from app.evaluate import rules_system
from app.semantic import load as load_layer


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


# --- loading (no database) --------------------------------------------------

def test_loads_the_gold_set():
    questions = load_questions(EVAL_DIR / "questions.yaml")
    assert len(questions) >= 20
    assert all(q.gold_sql for q in questions if q.answerable)
    assert all(q.why for q in questions if not q.answerable)


def test_ids_are_unique_across_both_suites():
    questions = load_questions(EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml")
    ids = [q.id for q in questions]
    assert len(ids) == len(set(ids))


def test_paraphrases_inherit_gold_sql():
    questions = load_questions(EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml")
    by_id = {q.id: q for q in questions}
    assert by_id["p01"].gold_sql == by_id["q01"].gold_sql
    assert "paraphrase" in by_id["p01"].tags


def test_paraphrases_inherit_refusal_expectation():
    questions = load_questions(EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml")
    by_id = {q.id: q for q in questions}
    assert by_id["p12"].expect == "refuse"


def test_paraphrases_avoid_the_declared_vocabulary():
    """If a paraphrase reuses a declared synonym the suite is not testing anything."""
    layer = load_layer()
    declared = set()
    for item in {**layer.metrics, **layer.dimensions}.values():
        declared |= {s.lower() for s in item.synonyms}

    questions = [q for q in load_questions(
        EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml"
    ) if "paraphrase" in q.tags]

    leaked = {
        q.id: s for q in questions for s in declared
        if f" {s} " in f" {q.question.lower()} "
    }
    assert not leaked, f"paraphrases reuse declared synonyms: {leaked}"


def test_rejects_a_dangling_like_reference(tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("- id: x01\n  like: nope\n  question: hello\n")
    with pytest.raises(ValueError, match="does not exist"):
        load_questions(EVAL_DIR / "questions.yaml", bad)


# --- report maths (no database) --------------------------------------------

def fake(verdicts):
    outcomes = []
    from app.evaluate import Outcome
    for i, v in enumerate(verdicts):
        q = Question(id=f"f{i}", question="q", gold_sql="select 1",
                     expect="answer" if v != "answered_anyway" else "refuse")
        outcomes.append(Outcome(q, v, elapsed_ms=float(i)))
    return Report(name="fake", outcomes=outcomes)


def test_accuracy_and_wrong_answer_counts():
    r = fake(["correct", "correct", "wrong", "missed", "answered_anyway", "error"])
    assert r.total == 6
    assert r.count("correct") == 2
    assert r.accuracy == pytest.approx(2 / 6)
    assert r.wrong_answers == 2  # wrong + answered_anyway
    assert r.count("missed") == 1


def test_median_latency_handles_even_and_odd():
    assert fake(["correct"] * 3).median_ms == 1.0
    assert fake(["correct"] * 4).median_ms == 1.5


# --- scoring against the real database -------------------------------------

integration = pytest.mark.skipif(not db_up(), reason="database not running")


@integration
def test_a_system_returning_gold_sql_is_correct():
    q = load_questions(EVAL_DIR / "questions.yaml")[0]
    outcome = score(q, lambda _: q.gold_sql)
    assert outcome.verdict == "correct"


@integration
def test_a_system_returning_the_wrong_number_is_wrong():
    q = load_questions(EVAL_DIR / "questions.yaml")[0]
    outcome = score(q, lambda _: "select 1")
    assert outcome.verdict == "wrong"


@integration
def test_declining_an_answerable_question_is_a_miss():
    q = load_questions(EVAL_DIR / "questions.yaml")[0]
    assert score(q, lambda _: None).verdict == "missed"


@integration
def test_declining_an_unanswerable_question_is_correct():
    q = next(q for q in load_questions(EVAL_DIR / "questions.yaml") if not q.answerable)
    assert score(q, lambda _: None).verdict == "correct"


@integration
def test_answering_an_unanswerable_question_is_penalised():
    q = next(q for q in load_questions(EVAL_DIR / "questions.yaml") if not q.answerable)
    assert score(q, lambda _: "select 1").verdict == "answered_anyway"


@integration
def test_broken_sql_is_an_error_not_a_wrong_answer():
    q = load_questions(EVAL_DIR / "questions.yaml")[0]
    assert score(q, lambda _: "select nope from sales.orders").verdict == "error"


@integration
def test_a_crashing_system_is_an_error():
    q = load_questions(EVAL_DIR / "questions.yaml")[0]

    def explode(_):
        raise RuntimeError("boom")

    assert score(q, explode).verdict == "error"


@integration
def test_row_order_does_not_matter_when_gold_has_no_order_by():
    q = Question(
        id="t1", question="x",
        gold_sql="select status, count(*) from sales.orders group by status",
    )
    shuffled = ("select status, count(*) from sales.orders "
                "group by status order by status desc")
    assert score(q, lambda _: shuffled).verdict == "correct"


@integration
def test_the_rules_baseline_scores_well_on_declared_vocabulary():
    layer = load_layer()
    report = run_suite("rules", rules_system(layer), load_questions(EVAL_DIR / "questions.yaml"))
    assert report.accuracy >= 0.90
    assert report.wrong_answers == 0, "the baseline must never show a wrong number"


@integration
def test_the_rules_baseline_collapses_on_paraphrases():
    """Documents the gap the model has to close. If this ever passes easily,
    the paraphrase suite has been watered down."""
    layer = load_layer()
    questions = [q for q in load_questions(
        EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml"
    ) if "paraphrase" in q.tags]
    report = run_suite("rules", rules_system(layer), questions)
    assert report.answerable_accuracy < 0.40
    assert report.wrong_answers == 0, "even when lost, it must not invent a number"


def test_the_verified_system_slots_into_the_harness():
    """The voting pipeline has to satisfy the same interface as the baseline.

    Checked with scripted candidates so this does not depend on a model: what
    matters is that a refusal reaches the harness as a decline, not as a wrong
    answer.
    """
    from app.evaluate import verified_system

    class FakeAnswer:
        def __init__(self, answered, sql):
            self.answered = answered
            self.sql = sql

    class Answering:
        def ask(self, question):
            return FakeAnswer(True, "select 1")

    class Declining:
        def ask(self, question):
            return FakeAnswer(False, "select 1")  # it has SQL but will not stand by it

    assert verified_system(Answering())("anything") == "select 1"
    assert verified_system(Declining())("anything") is None
