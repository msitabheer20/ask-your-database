"""Enforces the hazards declared in the semantic layer against real SQL.

Voting catches mistakes that candidates make independently. It cannot catch a
mistake they all make, and a language model asked for "revenue by category"
reaches for the same bad join every time: payments joined through order_items,
which multiplies every payment by the number of lines on its order. Five
candidates, three genuinely different queries, one shared error, unanimous
agreement, a number three times too large. Measured, not hypothetical.

So the hazards in semantic/joins.yaml are enforced here rather than merely
described to the model in the prompt. The prompt is advice; this is a rule.

The check is scope-aware, which is the difference between a useful rule and an
annoying one. The declared fix for the fan-out hazard is to aggregate one side
in a subquery before joining, and a query that does exactly that still mentions
both tables. Only tables joined together in the *same* query scope are a
problem, so that is what gets flagged.
"""

from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import build_scope

from .semantic import SemanticLayer

DIALECT = "postgres"


def scope_tables(sql: str) -> list[set[str]]:
    """Table names grouped by the query scope that joins them.

    A subquery is its own scope, so aggregating one side before joining puts
    the two tables in different groups, which is the whole point.
    """
    try:
        tree = sqlglot.parse_one(sql, dialect=DIALECT)
    except sqlglot.ParseError:
        return []
    if tree is None:
        return []

    root = build_scope(tree)
    if root is None:
        return []

    groups = []
    for scope in root.traverse():
        names = set()
        for source in scope.selected_sources.values():
            node = source[0] if isinstance(source, tuple) else source
            if isinstance(node, exp.Table):
                names.add(node.name)
        if names:
            groups.append(names)
    return groups


class HazardChecker:
    """Callable that returns the hazards one query trips, if any."""

    def __init__(self, layer: SemanticLayer):
        # Single-table hazards are advice for the prompt, not something that
        # can be judged from the table list alone, so they are skipped here.
        self.hazards = [h for h in layer.hazards if len(set(h.tables)) > 1]

    def __call__(self, sql: str) -> list[str]:
        groups = scope_tables(sql)
        if not groups:
            return []

        tripped = []
        for hazard in self.hazards:
            group = set(hazard.tables)
            if any(group <= scope for scope in groups):
                problem = " ".join(hazard.problem.split())
                fix = " ".join(hazard.fix.split()) if hazard.fix else ""
                message = f"joins {', '.join(sorted(group))} in one scope: {problem}"
                tripped.append(f"{message} {fix}".strip())
        return tripped
