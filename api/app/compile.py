"""Builds SQL from a semantic layer request, deterministically.

No language model anywhere in this file. It exists for two reasons:

  1. it is the baseline the model has to beat in the eval, and a baseline that
     needs no tokens is the honest one to compare against
  2. it proves the semantic layer is executable rather than decorative

It refuses in one case on purpose. If answering would require joining two tables
that fan out against each other, it raises instead of returning a number that is
quietly multiplied by the average line count.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import date

import sqlglot
from sqlglot import exp

from .guard import check as guard_check
from .semantic import Dimension, Metric, SemanticLayer

DIALECT = "postgres"


class CompileError(Exception):
    """Cannot build a trustworthy query for this request."""


@dataclass
class CompiledQuery:
    sql: str
    metric: str
    dimension: str | None
    tables: list[str]
    definitions_used: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _tables_in(snippet: str) -> list[str]:
    tree = sqlglot.parse_one(snippet, dialect=DIALECT)
    seen: list[str] = []
    for column in tree.find_all(exp.Column):
        if column.table and column.table not in seen:
            seen.append(column.table)
    return seen


def _adjacency(layer: SemanticLayer) -> dict[str, list[tuple[str, str]]]:
    """Undirected join graph: table -> [(neighbour, condition)]."""
    graph: dict[str, list[tuple[str, str]]] = {}
    for join in layer.joins:
        graph.setdefault(join.source, []).append((join.to, join.condition))
        graph.setdefault(join.to, []).append((join.source, join.condition))
    return graph


def _plan_joins(
    root: str, required: set[str], layer: SemanticLayer
) -> list[tuple[str, str]]:
    """Shortest paths from what we already have to each table still needed.

    Returns [(table_to_join, condition)] in an order where every condition only
    references tables already in the FROM clause.
    """
    graph = _adjacency(layer)
    included = {root}
    plan: list[tuple[str, str]] = []

    for target in sorted(required - included):
        if target in included:
            continue

        # multi-source BFS from everything already joined
        previous: dict[str, tuple[str, str]] = {}
        queue = deque(included)
        seen = set(included)
        while queue and target not in previous:
            current = queue.popleft()
            for neighbour, condition in graph.get(current, []):
                if neighbour in seen:
                    continue
                seen.add(neighbour)
                previous[neighbour] = (current, condition)
                queue.append(neighbour)

        if target not in previous:
            raise CompileError(f"no join path from {root} to {target}")

        # walk back to the first table already included
        path: list[tuple[str, str]] = []
        node = target
        while node not in included:
            parent, condition = previous[node]
            path.append((node, condition))
            node = parent
        for table, condition in reversed(path):
            plan.append((table, condition))
            included.add(table)

    return plan


def _check_hazards(tables: set[str], layer: SemanticLayer) -> None:
    for hazard in layer.hazards:
        group = set(hazard.tables)
        if len(group) > 1 and group <= tables:
            fix = f" {' '.join(hazard.fix.split())}" if hazard.fix else ""
            raise CompileError(
                f"refusing to join {', '.join(sorted(group))}: "
                f"{' '.join(hazard.problem.split())}{fix}"
            )


def compile_request(
    layer: SemanticLayer,
    metric: str,
    *,
    dimension: str | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
    max_rows: int = 5000,
) -> CompiledQuery:
    resolved = layer.resolve(metric)
    if resolved is None:
        raise CompileError(f"no metric called {metric!r}")
    metric_name, metric_def = resolved
    if not isinstance(metric_def, Metric):
        raise CompileError(f"{metric!r} is a dimension, not a metric")

    definitions = [f"metric {metric_name} = {' '.join(metric_def.sql.split())}"]

    dimension_name: str | None = None
    dimension_def: Dimension | None = None
    if dimension:
        found = layer.resolve(dimension)
        if found is None:
            raise CompileError(f"no dimension called {dimension!r}")
        dimension_name, candidate = found
        if not isinstance(candidate, Dimension):
            raise CompileError(f"{dimension!r} is a metric, not a dimension")
        dimension_def = candidate
        definitions.append(f"dimension {dimension_name} = {dimension_def.sql}")

    required: set[str] = set()
    for snippet in [metric_def.sql, *metric_def.filters]:
        required |= set(_tables_in(snippet))
    if metric_def.date_column:
        required.add(metric_def.date_column.split(".")[0])
    if dimension_def:
        required |= set(_tables_in(dimension_def.sql))

    if (start or end) and not metric_def.date_column:
        raise CompileError(f"metric {metric_name} has no date column, cannot filter by date")

    root = _tables_in(metric_def.sql)[0]
    plan = _plan_joins(root, required, layer)
    all_tables = [root, *(t for t, _ in plan)]

    _check_hazards(set(all_tables), layer)

    notes: list[str] = []
    where = [" ".join(f.split()) for f in metric_def.filters]
    if metric_def.filters:
        definitions.append(f"filter from {metric_name}: {' and '.join(where)}")
    if start:
        where.append(f"{metric_def.date_column} >= '{start.isoformat()}'")
    if end:
        where.append(f"{metric_def.date_column} < '{end.isoformat()}'")
    if start or end:
        notes.append(f"dated by {metric_def.date_column}")

    measure = " ".join(metric_def.sql.split())
    select = [f"{measure} as {metric_name}"]
    if dimension_def:
        select.insert(0, f"{dimension_def.sql} as {dimension_name}")

    lines = [f"select {', '.join(select)}", f"from {root}"]
    lines += [f"join {table} on {condition}" for table, condition in plan]
    if where:
        lines.append("where " + "\n  and ".join(where))
    if dimension_def:
        lines.append("group by 1")
        lines.append("order by 2 desc nulls last")
        lines.append(f"limit {limit or 50}")
    elif limit:
        lines.append(f"limit {limit}")

    raw = "\n".join(lines)

    # the compiler's own output goes through the same guard as model output
    guarded = guard_check(raw, allowed_tables=set(all_tables), max_rows=max_rows)
    notes.extend(guarded.notes)

    return CompiledQuery(
        sql=guarded.sql,
        metric=metric_name,
        dimension=dimension_name,
        tables=all_tables,
        definitions_used=definitions,
        notes=notes,
    )
