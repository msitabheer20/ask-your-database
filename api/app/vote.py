"""The verification layer: run every candidate, compare answers, decide whether
we trust the result enough to show it.

This is the part of the system that earns trust. A model writing SQL is
ordinary; a model that *knows when it is probably wrong* is not. The signal
used here is agreement between independently drafted queries, measured on the
result sets rather than on the SQL text, because two queries can look nothing
alike and mean the same thing.

Three things make this harder than counting votes, and all three are handled
below rather than ignored:

  * Agreement between identical queries is not evidence. If every candidate is
    the same query, they will agree whatever happens, and the confidence number
    would be a lie. So agreement and diversity are reported separately: a
    single-query consensus is answered but marked unverified, because "nothing
    independently confirmed this" is true while "this is probably wrong" is
    not. Trivial questions converge on one obvious query, and refusing those
    outright would make the system useless on the easy half of its job.
  * An empty result set is a magnet. Many different mistakes produce zero rows
    (a typo in a filter, the wrong date range, an inner join that matches
    nothing), so wrong queries agree on "nothing" far more easily than they
    agree on a number. Empty winners are held to a higher bar.
  * Candidates that fail do not get a vote, but a high failure rate is itself
    information about the question, so it is reported rather than discarded.

A candidate can also be thrown out for tripping a declared hazard, which is
checked before it runs. That check is injected rather than imported, so this
module stays ignorant of the semantic layer.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Callable, Collection

from .execute import ExecutionError, QueryResult, run
from .fingerprint import fingerprint_result
from .guard import GuardError, check as guard_check

# A runner takes validated SQL and returns a QueryResult. Swappable so the
# voting logic can be tested without a database.
Runner = Callable[[str], QueryResult]

# Returns the declared hazards a query trips, empty if it is clean.
HazardCheck = Callable[[str], list[str]]


@dataclass
class Candidate:
    """One drafted query and whatever became of it."""

    sql: str
    checked_sql: str | None = None
    result: QueryResult | None = None
    fingerprint: str | None = None
    error: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def voted(self) -> bool:
        return self.fingerprint is not None


@dataclass
class Cluster:
    """Candidates whose result sets are indistinguishable."""

    fingerprint: str
    members: list[Candidate]

    @property
    def size(self) -> int:
        return len(self.members)

    @property
    def distinct_queries(self) -> int:
        return len({m.checked_sql for m in self.members})

    @property
    def representative(self) -> Candidate:
        # Shortest query wins, ties broken by text, so the pick is stable.
        return min(self.members, key=lambda c: (len(c.checked_sql or ""), c.checked_sql or ""))

    @property
    def result(self) -> QueryResult:
        return self.representative.result  # type: ignore[return-value]


@dataclass(frozen=True)
class Policy:
    """When an answer is trustworthy enough to show.

    Defaults are deliberately strict: showing a wrong number costs more than
    saying "I am not sure", which is the entire premise of the project.
    """

    threshold: float = 0.6
    min_voters: int = 2
    # Two or more genuinely different queries must agree for an answer to count
    # as verified. Off means never mark anything unverified.
    require_diversity: bool = True
    # Refuse outright rather than answering with verified=False. Strict mode,
    # for when a wrong number is much worse than no number.
    refuse_unverified: bool = False
    empty_result_needs_unanimity: bool = True


class Refusal:
    """Why an answer was withheld, as a word rather than a sentence.

    The prose in ``reason`` is written for whoever asked the question, so it
    names concrete numbers and gets rewritten whenever the wording improves.
    Nothing downstream should have to match on it. These codes are the stable
    half: they say which class of doubt stopped the answer, which is what a
    dashboard groups by, what an alert fires on, and what tells you whether a
    week of refusals was the model failing or the questions being vague.
    """

    # Nothing to vote on.
    NO_QUESTION = "no_question"
    NEEDS_CLARIFICATION = "needs_clarification"
    NO_DRAFT = "no_draft"
    NO_CANDIDATE_RAN = "no_candidate_ran"
    HAZARD = "hazard"
    TOO_FEW_VOTERS = "too_few_voters"
    # Ran, and the agreement was not convincing.
    NO_INDEPENDENT_QUERY = "no_independent_query"
    SPLIT_DECISION = "split_decision"
    BELOW_THRESHOLD = "below_threshold"
    EMPTY_RESULT = "empty_result"


@dataclass
class Verdict:
    answered: bool
    reason: str
    confidence: float
    clusters: list[Cluster]
    candidates: list[Candidate]
    policy: Policy
    verified: bool = True
    # Empty on an answer: there is nothing to explain when nothing was refused.
    refusal: str = ""

    @property
    def voters(self) -> int:
        return sum(1 for c in self.candidates if c.voted)

    @property
    def winner(self) -> Cluster | None:
        return self.clusters[0] if self.clusters else None

    @property
    def sql(self) -> str | None:
        w = self.winner
        return w.representative.checked_sql if w else None

    @property
    def result(self) -> QueryResult | None:
        w = self.winner
        return w.result if w else None

    @property
    def distinct_queries(self) -> int:
        return len({c.checked_sql for c in self.candidates if c.voted})

    @property
    def failures(self) -> list[str]:
        return [c.error for c in self.candidates if c.error]

    def explain(self) -> str:
        """One readable paragraph. This is what a reviewer reads."""
        lines = [
            f"{len(self.candidates)} candidates drafted, "
            f"{self.voters} ran, "
            f"{self.distinct_queries} genuinely different queries."
        ]
        for i, cluster in enumerate(self.clusters):
            mark = "->" if i == 0 and self.answered else "  "
            lines.append(
                f"{mark} {cluster.size} agreed on {cluster.fingerprint} "
                f"({_preview(cluster.result)})"
            )
        if self.answered and self.verified:
            lines.append(f"answered, confidence {self.confidence:.0%}")
        elif self.answered:
            lines.append(f"answered UNVERIFIED, confidence {self.confidence:.0%}: {self.reason}")
        else:
            lines.append(f"declined: {self.reason}")
        return "\n".join(lines)


def _preview(result: QueryResult | None, limit: int = 2) -> str:
    if result is None:
        return "no result"
    if not result.rows:
        return "0 rows"
    head = ", ".join(str(v) for v in result.rows[0])
    if result.row_count > limit:
        return f"{result.row_count} rows, first: {head}"
    return f"{result.row_count} row(s): {head}"


def evaluate_candidate(
    sql: str,
    *,
    allowed_tables: Collection[str] | None = None,
    max_rows: int = 5000,
    runner: Runner = run,
    hazard_check: HazardCheck | None = None,
) -> Candidate:
    """Guard, check hazards, run, fingerprint. Never raises."""
    candidate = Candidate(sql=sql)

    try:
        guarded = guard_check(sql, allowed_tables=allowed_tables, max_rows=max_rows)
    except GuardError as e:
        candidate.error = f"rejected: {e}"
        return candidate

    candidate.checked_sql = guarded.sql
    candidate.notes = list(guarded.notes)

    # Before running it: a query that trips a declared hazard returns a wrong
    # number without failing, so it must not be allowed to vote. Checked after
    # the guard because the guard is what qualifies the table names.
    if hazard_check is not None:
        tripped = hazard_check(guarded.sql)
        if tripped:
            candidate.error = "hazard: " + "; ".join(tripped)
            return candidate

    try:
        candidate.result = runner(guarded.sql)
    except ExecutionError as e:
        candidate.error = f"failed: {e}"
        return candidate

    candidate.fingerprint = fingerprint_result(candidate.result, guarded.sql)
    return candidate


def verify(
    sqls: Collection[str],
    *,
    policy: Policy | None = None,
    allowed_tables: Collection[str] | None = None,
    max_rows: int = 5000,
    runner: Runner = run,
    hazard_check: HazardCheck | None = None,
) -> Verdict:
    """Run every candidate and decide whether their agreement is convincing."""
    policy = policy or Policy()
    candidates = [
        evaluate_candidate(
            sql,
            allowed_tables=allowed_tables,
            max_rows=max_rows,
            runner=runner,
            hazard_check=hazard_check,
        )
        for sql in sqls
    ]
    return decide(candidates, policy=policy)


def decide(candidates: list[Candidate], *, policy: Policy | None = None) -> Verdict:
    """The policy, separated from the plumbing so it can be read and tested alone."""
    policy = policy or Policy()
    clusters = _cluster(candidates)
    voters = sum(1 for c in candidates if c.voted)

    def refuse(
        reason: str, code: str, confidence: float = 0.0, verified: bool = False
    ) -> Verdict:
        return Verdict(
            answered=False,
            reason=reason,
            refusal=code,
            confidence=confidence,
            clusters=clusters,
            candidates=candidates,
            policy=policy,
            verified=verified,
        )

    if not clusters:
        hazards = [c.error for c in candidates if (c.error or "").startswith("hazard:")]
        if hazards and len(hazards) == len([c for c in candidates if c.error]):
            # Every candidate walked into the same declared trap. That is a
            # refusal with a real explanation, not a generic failure.
            return refuse(hazards[0], Refusal.HAZARD)
        detail = candidates[0].error if len(candidates) == 1 and candidates[0].error else None
        return refuse(detail or "no candidate ran successfully", Refusal.NO_CANDIDATE_RAN)

    if voters < policy.min_voters:
        return refuse(
            f"only {voters} of {len(candidates)} candidates ran, "
            f"so there was nothing to check the answer against",
            Refusal.TOO_FEW_VOTERS,
        )

    winner = clusters[0]
    confidence = winner.size / voters

    # Agreement between copies of one query is not independent evidence. It is
    # not a reason to call the answer wrong either, so it downgrades rather
    # than refuses unless the policy says otherwise.
    distinct = len({c.checked_sql for c in candidates if c.voted})
    unverified = policy.require_diversity and distinct < 2
    if unverified and policy.refuse_unverified:
        return refuse(
            "every candidate was the same query, so nothing independently "
            "confirms it",
            Refusal.NO_INDEPENDENT_QUERY,
            confidence,
        )

    if len(clusters) > 1 and clusters[1].size == winner.size:
        return refuse(
            f"split decision: {winner.size} candidates each for "
            f"{len(clusters)} different answers",
            Refusal.SPLIT_DECISION,
            confidence,
        )

    if confidence < policy.threshold:
        return refuse(
            f"only {winner.size} of {voters} candidates agreed "
            f"({confidence:.0%}, below the {policy.threshold:.0%} bar)",
            Refusal.BELOW_THRESHOLD,
            confidence,
        )

    # Zero rows is the easiest thing for wrong queries to agree on.
    if policy.empty_result_needs_unanimity and not winner.result.rows:
        if winner.size < voters:
            return refuse(
                "the leading answer is an empty result, which wrong queries "
                "agree on too easily, and agreement was not unanimous",
                Refusal.EMPTY_RESULT,
                confidence,
            )

    return Verdict(
        answered=True,
        reason=(
            "every candidate wrote the same query, so this number is not "
            "independently confirmed"
            if unverified
            else ""
        ),
        confidence=confidence,
        clusters=clusters,
        candidates=candidates,
        policy=policy,
        verified=not unverified,
    )


def _cluster(candidates: list[Candidate]) -> list[Cluster]:
    """Group by result fingerprint, biggest group first.

    Ties are broken by fingerprint so the ordering never depends on the order
    the candidates happened to arrive in.
    """
    groups: dict[str, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        if candidate.fingerprint is not None:
            groups[candidate.fingerprint].append(candidate)

    clusters = [Cluster(fingerprint=fp, members=members) for fp, members in groups.items()]
    clusters.sort(key=lambda c: (-c.size, c.fingerprint))
    return clusters
