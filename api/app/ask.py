"""Question in, verified answer or an honest refusal out.

This is where the pieces meet: the schema and the semantic layer become a
prompt, the model drafts candidates, the guard throws out anything that is not
a plain SELECT, each survivor runs under the read-only role with a cost
ceiling, and vote.py decides whether the agreement between the results is
strong enough to show a number.

Every answer carries the whole trail -- how many candidates ran, what the
rival answers were, which query was actually executed -- because an analytics
answer nobody can check is not worth much more than a guess.
"""

from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .clarify import Clarification, clarification_for
from .config import settings
from .generate import Generator
from .hazard import HazardChecker
from .introspect import Catalog, introspect
from .semantic import SemanticLayer, load as load_semantic
from .vote import Policy, Refusal, Verdict, verify


@dataclass
class RivalAnswer:
    """One of the answers that lost, kept so the user can see the ambiguity."""

    fingerprint: str
    votes: int
    row_count: int
    first_row: list[Any]
    sql: str


@dataclass
class Answer:
    question: str
    answered: bool
    verified: bool = True
    reason: str = ""
    # One of vote.Refusal, empty when nothing was refused. The prose in
    # `reason` is for the person asking; this is for anything counting.
    refusal: str = ""
    confidence: float = 0.0
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    truncated: bool = False
    clarify: Clarification | None = None
    drafted: int = 0
    ran: int = 0
    distinct_queries: int = 0
    rivals: list[RivalAnswer] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    elapsed_ms: float = 0.0


def jsonable(value: Any) -> Any:
    """Postgres hands back Decimal and date objects; JSON does not take them."""
    if isinstance(value, Decimal):
        # str, not float: a money total should not pick up binary rounding on
        # its way to the browser.
        return str(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [jsonable(v) for v in value]
    return value


class Asker:
    """Holds the expensive, slow-changing context so each question is cheap.

    The schema and the semantic layer are read once. Both change when someone
    edits them, not between questions, so re-reading per request would be
    paying for nothing.
    """

    def __init__(
        self,
        generator: Generator,
        *,
        catalog: Catalog | None = None,
        layer: SemanticLayer | None = None,
        policy: Policy | None = None,
        schema: str = "sales",
    ):
        self.generator = generator
        self.schema = schema
        self._catalog = catalog
        self._layer = layer
        self._hazard_check: HazardChecker | None = None
        # Settings rather than a bare Policy(), so the bar can be moved with an
        # environment variable instead of a code change.
        self.policy = policy or Policy(
            threshold=settings.confidence_threshold,
            refuse_unverified=settings.strict,
        )

    @property
    def catalog(self) -> Catalog:
        if self._catalog is None:
            self._catalog = introspect(schema=self.schema)
        return self._catalog

    @property
    def layer(self) -> SemanticLayer:
        if self._layer is None:
            self._layer = load_semantic()
        return self._layer

    @property
    def hazard_check(self) -> HazardChecker:
        if self._hazard_check is None:
            self._hazard_check = HazardChecker(self.layer)
        return self._hazard_check

    def ask(self, question: str, *, n: int | None = None) -> Answer:
        started = time.perf_counter()
        question = (question or "").strip()
        if not question:
            return Answer(
                question=question,
                answered=False,
                reason="no question asked",
                refusal=Refusal.NO_QUESTION,
            )

        # Before spending a model call: a question that ranks without saying by
        # what has no single right answer, and agreement between candidates
        # would only measure how alike they are, not whether they are right.
        if settings.clarify:
            needed = clarification_for(question, self.layer)
            if needed is not None:
                return Answer(
                    question=question,
                    answered=False,
                    reason=str(needed),
                    refusal=Refusal.NEEDS_CLARIFICATION,
                    clarify=needed,
                    elapsed_ms=(time.perf_counter() - started) * 1000,
                )

        drafts = self.generator.draft(question, n)
        problems = [d.error for d in drafts if d.error]
        sqls = [d.sql for d in drafts if d.sql]

        if not sqls:
            return Answer(
                question=question,
                answered=False,
                reason="the model did not produce a usable query",
                refusal=Refusal.NO_DRAFT,
                drafted=len(drafts),
                problems=problems,
                elapsed_ms=(time.perf_counter() - started) * 1000,
            )

        verdict = verify(
            sqls,
            policy=self.policy,
            allowed_tables=self.catalog.table_names,
            hazard_check=self.hazard_check,
        )
        answer = self._from_verdict(question, verdict)
        answer.drafted = len(drafts)
        answer.problems = problems + verdict.failures
        answer.elapsed_ms = (time.perf_counter() - started) * 1000
        return answer

    def _from_verdict(self, question: str, verdict: Verdict) -> Answer:
        rivals = [
            RivalAnswer(
                fingerprint=c.fingerprint,
                votes=c.size,
                row_count=c.result.row_count,
                first_row=jsonable(list(c.result.rows[0])) if c.result.rows else [],
                sql=c.representative.checked_sql or "",
            )
            for c in verdict.clusters[1:]
        ]

        answer = Answer(
            question=question,
            answered=verdict.answered,
            verified=verdict.verified,
            reason=verdict.reason,
            refusal=verdict.refusal,
            confidence=verdict.confidence,
            ran=verdict.voters,
            distinct_queries=verdict.distinct_queries,
            rivals=rivals,
        )

        result = verdict.result
        if verdict.answered and result is not None:
            answer.sql = verdict.sql
            answer.columns = list(result.columns)
            answer.rows = [jsonable(list(r)) for r in result.rows]
            answer.truncated = result.truncated
        elif result is not None:
            # Refused, but the leading answer is still shown as the thing we
            # would have said, so the refusal can be judged rather than trusted.
            answer.sql = verdict.sql

        return answer
