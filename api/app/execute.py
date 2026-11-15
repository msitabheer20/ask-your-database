"""Runs one already-validated query, with a cost ceiling in front of it.

EXPLAIN (without ANALYZE) gives postgres' own estimate without running anything,
so a runaway query is refused before it starts rather than killed halfway through.
The 8 second statement_timeout on the role is the backstop for anything the
estimate gets wrong.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import psycopg

from .config import settings
from .db import read_only_cursor


class ExecutionError(Exception):
    """The database refused the query. Message is postgres' own."""


class CostTooHigh(ExecutionError):
    """Plan estimate above the ceiling. Nothing was run."""


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple]
    cost: float
    elapsed_ms: float
    truncated: bool = False

    @property
    def row_count(self) -> int:
        return len(self.rows)


def estimate_cost(cur, sql: str) -> float:
    cur.execute(f"explain (format json) {sql}")
    plan = cur.fetchone()[0]
    return float(plan[0]["Plan"]["Total Cost"])


def run(sql: str, *, max_cost: float | None = None, max_rows: int | None = None) -> QueryResult:
    max_cost = settings.max_cost if max_cost is None else max_cost
    max_rows = settings.max_rows if max_rows is None else max_rows

    with read_only_cursor() as cur:
        try:
            cost = estimate_cost(cur, sql)
        except psycopg.Error as e:
            raise ExecutionError(str(e).strip()) from e

        if cost > max_cost:
            raise CostTooHigh(
                f"estimated plan cost {cost:,.0f} is above the ceiling of {max_cost:,.0f}"
            )

        started = time.perf_counter()
        try:
            cur.execute(sql)
            fetched = cur.fetchmany(max_rows + 1)
        except psycopg.Error as e:
            raise ExecutionError(str(e).strip()) from e
        elapsed_ms = (time.perf_counter() - started) * 1000

        columns = [d.name for d in cur.description] if cur.description else []

    return QueryResult(
        columns=columns,
        rows=[tuple(r) for r in fetched[:max_rows]],
        cost=cost,
        elapsed_ms=elapsed_ms,
        truncated=len(fetched) > max_rows,
    )
