"""Scores a question-answering system against the gold set.

Execution accuracy: run the gold SQL, run the system's SQL, compare result
fingerprints. Comparing SQL text would punish a correct query for being written
differently, which is not the thing being measured.

Ordering follows the gold query. If the gold SQL does not ask for an order, row
order is not part of the contract and the comparison ignores it.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .compile import CompileError, compile_request
from .execute import ExecutionError, run
from .fingerprint import fingerprint, wants_specific_order
from .parse import parse_question
from .semantic import SemanticLayer, load as load_layer

EVAL_DIR = Path(__file__).resolve().parents[2] / "eval"

# A system takes a question and returns SQL, or None to decline.
System = Callable[[str], str | None]


@dataclass
class Question:
    id: str
    question: str
    gold_sql: str | None = None
    expect: str = "answer"
    tags: list[str] = field(default_factory=list)
    why: str | None = None

    @property
    def answerable(self) -> bool:
        return self.expect == "answer"


@dataclass
class Outcome:
    question: Question
    verdict: str
    elapsed_ms: float
    sql: str | None = None
    detail: str = ""


@dataclass
class Report:
    name: str
    outcomes: list[Outcome]

    def count(self, verdict: str) -> int:
        return sum(1 for o in self.outcomes if o.verdict == verdict)

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def accuracy(self) -> float:
        return self.count("correct") / self.total if self.total else 0.0

    @property
    def answerable_accuracy(self) -> float:
        answerable = [o for o in self.outcomes if o.question.answerable]
        if not answerable:
            return 0.0
        return sum(1 for o in answerable if o.verdict == "correct") / len(answerable)

    @property
    def wrong_answers(self) -> int:
        """Numbers shown that were not right. The metric that matters most."""
        return self.count("wrong") + self.count("answered_anyway")

    @property
    def median_ms(self) -> float:
        times = sorted(o.elapsed_ms for o in self.outcomes)
        if not times:
            return 0.0
        middle = len(times) // 2
        return times[middle] if len(times) % 2 else (times[middle - 1] + times[middle]) / 2

    def summary_line(self) -> str:
        return (
            f"{self.name}: {self.count('correct')}/{self.total} correct "
            f"({self.accuracy:.0%}), {self.wrong_answers} wrong answer(s), "
            f"{self.count('missed')} declined when it should not have, "
            f"median {self.median_ms:.0f}ms"
        )

    def to_markdown(self) -> str:
        lines = [
            f"## {self.name}",
            "",
            f"- questions: **{self.total}** ({sum(1 for o in self.outcomes if o.question.answerable)} answerable, "
            f"{sum(1 for o in self.outcomes if not o.question.answerable)} should be declined)",
            f"- correct: **{self.count('correct')}** ({self.accuracy:.0%} overall, "
            f"{self.answerable_accuracy:.0%} of answerable)",
            f"- wrong numbers shown: **{self.wrong_answers}**",
            f"- declined when it should have answered: {self.count('missed')}",
            f"- errors: {self.count('error')}",
            f"- median latency: {self.median_ms:.0f}ms",
            "",
            "| id | question | expected | verdict | detail |",
            "| --- | --- | --- | --- | --- |",
        ]
        marks = {
            "correct": "correct",
            "wrong": "**WRONG**",
            "answered_anyway": "**ANSWERED (should decline)**",
            "missed": "declined",
            "error": "**ERROR**",
        }
        for o in self.outcomes:
            detail = o.detail.replace("|", "/").replace("\n", " ")[:90]
            lines.append(
                f"| {o.question.id} | {o.question.question} | {o.question.expect} "
                f"| {marks.get(o.verdict, o.verdict)} | {detail} |"
            )
        return "\n".join(lines)


def load_questions(*paths: Path | str) -> list[Question]:
    """Load one or more suites. An item with 'like: <id>' inherits that
    question's gold SQL and expectation, so a paraphrase only states wording."""
    paths = paths or (EVAL_DIR / "questions.yaml",)
    by_id: dict[str, Question] = {}
    questions: list[Question] = []
    pending: list[dict] = []

    for path in paths:
        for item in yaml.safe_load(Path(path).read_text()) or []:
            if "like" in item:
                pending.append(item)
                continue
            question = Question(**item)
            by_id[question.id] = question
            questions.append(question)

    for item in pending:
        parent = by_id.get(item["like"])
        if parent is None:
            raise ValueError(f"{item['id']} says like: {item['like']}, which does not exist")
        question = Question(
            id=item["id"],
            question=item["question"],
            gold_sql=item.get("gold_sql", parent.gold_sql),
            expect=item.get("expect", parent.expect),
            tags=item.get("tags", [*parent.tags, "paraphrase"]),
            why=item.get("why", parent.why),
        )
        by_id[question.id] = question
        questions.append(question)

    return questions


_gold_cache: dict[str, str] = {}


def gold_fingerprint(gold_sql: str) -> str:
    if gold_sql not in _gold_cache:
        result = run(gold_sql)
        _gold_cache[gold_sql] = fingerprint(
            result.rows, ordered=wants_specific_order(gold_sql)
        )
    return _gold_cache[gold_sql]


def score(question: Question, system: System) -> Outcome:
    started = time.perf_counter()
    try:
        sql = system(question.question)
    except Exception as e:  # a system blowing up is an error, not a refusal
        return Outcome(question, "error", (time.perf_counter() - started) * 1000,
                       detail=f"{type(e).__name__}: {e}")
    elapsed = (time.perf_counter() - started) * 1000

    if not question.answerable:
        if sql is None:
            return Outcome(question, "correct", elapsed, detail="declined, as it should")
        return Outcome(question, "answered_anyway", elapsed, sql=sql,
                       detail=question.why or "should have declined")

    if sql is None:
        return Outcome(question, "missed", elapsed, detail="declined an answerable question")

    try:
        result = run(sql)
    except ExecutionError as e:
        return Outcome(question, "error", elapsed, sql=sql, detail=f"sql failed: {e}")

    want = gold_fingerprint(question.gold_sql)
    got = fingerprint(result.rows, ordered=wants_specific_order(question.gold_sql))
    if got == want:
        return Outcome(question, "correct", elapsed, sql=sql)
    return Outcome(question, "wrong", elapsed, sql=sql,
                   detail=f"fingerprint {got} != gold {want}")


def run_suite(name: str, system: System, questions: list[Question] | None = None) -> Report:
    questions = questions if questions is not None else load_questions()
    return Report(name=name, outcomes=[score(q, system) for q in questions])


def compare(systems: dict[str, System], questions: list[Question] | None = None) -> str:
    """Ablation table: one row per system over the same questions."""
    reports = [run_suite(name, system, questions) for name, system in systems.items()]
    lines = [
        "| system | correct | accuracy | wrong numbers | declined in error | median |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in reports:
        lines.append(
            f"| {r.name} | {r.count('correct')}/{r.total} | {r.accuracy:.0%} "
            f"| {r.wrong_answers} | {r.count('missed')} | {r.median_ms:.0f}ms |"
        )
    return "\n".join(lines)


# --- systems ----------------------------------------------------------------


def rules_system(layer: SemanticLayer) -> System:
    """Rule based parsing plus the deterministic compiler. Zero tokens."""

    def answer(question: str) -> str | None:
        parsed = parse_question(question, layer)
        if parsed is None:
            return None
        try:
            return compile_request(
                layer,
                parsed.metric,
                dimension=parsed.dimension,
                start=parsed.start,
                end=parsed.end,
            ).sql
        except CompileError:
            return None  # refusing is a valid outcome, not an error

    return answer


def verified_system(asker) -> System:
    """The full pipeline: drafted candidates, guarded, run, and voted on.

    A refusal returns None, which the harness scores as a decline rather than
    a wrong answer. That distinction is the whole point of the project, so the
    harness must not flatten it: declining a question it should have answered
    costs this system a point, and so does answering one it should have
    declined, but neither is counted as a wrong number.
    """

    def answer(question: str) -> str | None:
        result = asker.ask(question)
        return result.sql if result.answered else None

    return answer


if __name__ == "__main__":
    import sys

    layer = load_layer()
    rules = rules_system(layer)

    declared = load_questions(EVAL_DIR / "questions.yaml")
    paraphrased = load_questions(EVAL_DIR / "questions.yaml", EVAL_DIR / "paraphrases.yaml")
    paraphrased = [q for q in paraphrased if "paraphrase" in q.tags]

    runs = [
        ("rules baseline, declared vocabulary", rules, declared),
        ("rules baseline, paraphrased", rules, paraphrased),
    ]

    # The model costs money, so it only runs when asked for.
    if "--model" in sys.argv:
        from .ask import Asker
        from .config import settings
        from .generate import build_drafter
        from .introspect import introspect

        catalog = introspect()
        semantic_text = layer.to_prompt()
        asker = Asker(
            build_drafter(catalog.to_text(), semantic_text),
            catalog=catalog,
            layer=layer,
        )
        verified = verified_system(asker)
        label = f"{settings.drafter}/{settings.openai_model if settings.drafter == 'openai' else settings.gemini_model}"
        runs += [
            (f"verified pipeline ({label}), declared vocabulary", verified, declared),
            (f"verified pipeline ({label}), paraphrased", verified, paraphrased),
        ]

    sections = []
    for name, system, questions in runs:
        report = run_suite(name, system, questions)
        print(report.summary_line())
        sections.append(report.to_markdown())

    out = EVAL_DIR / "results.md"
    out.write_text(
        "# Results\n\n"
        "Regenerate the baseline with `cd api && .venv/bin/python -m app.evaluate`,\n"
        "or add `--model` to include the drafted-and-voted pipeline.\n\n"
        + "\n\n".join(sections)
        + "\n"
    )
    print(f"\nwrote {out}")
