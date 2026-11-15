"""Turns a result set into a short stable string, so two candidate queries can be
compared for agreement.

Deciding when two result sets are "the same answer" is the whole confidence
signal, and every rule here is a judgement call:

  * Numbers are rounded to 4 decimal places. sum(numeric) and sum(float) of the
    same data differ in the last bits; that is not a disagreement worth refusing
    over.
  * int, float and Decimal of equal value compare equal. count(*) returning 20000
    and sum(1) returning Decimal('20000') are the same answer.
  * Row order is ignored unless the query actually asked for an order. Two
    correct queries often emit groups in different orders.
  * Column order and column names are ignored. Candidates alias differently and
    put the measure before or after the dimension. This is the loosest rule and
    it can in principle make two different results look equal; see the test that
    documents the collision.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, time
from decimal import Decimal, ROUND_HALF_UP

import sqlglot

ROUND_DP = 4
_QUANTUM = Decimal(1).scaleb(-ROUND_DP)


def _normalise(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return f"b:{int(value)}"
    if isinstance(value, (int, float, Decimal)):
        d = Decimal(str(value)).quantize(_QUANTUM, rounding=ROUND_HALF_UP).normalize()
        if d == 0:  # -0 and 0 are the same number
            d = Decimal(0)
        return f"n:{d:f}"
    if isinstance(value, (datetime, date, time)):
        return f"t:{value.isoformat()}"
    if isinstance(value, (list, tuple)):
        return "a:[" + ",".join(_normalise(v) for v in value) + "]"
    return "s:" + str(value).strip()


def wants_specific_order(sql: str) -> bool:
    """True if the query has an ORDER BY, in which case row order is meaningful."""
    try:
        tree = sqlglot.parse_one(sql, dialect="postgres")
    except sqlglot.ParseError:
        return False
    return tree is not None and tree.args.get("order") is not None


def fingerprint(
    rows,
    *,
    ordered: bool = False,
    column_order_matters: bool = False,
) -> str:
    canonical = [[_normalise(v) for v in row] for row in rows]

    if not column_order_matters:
        canonical = [sorted(row) for row in canonical]
    if not ordered:
        canonical.sort()

    payload = json.dumps(canonical, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def fingerprint_result(result, sql: str) -> str:
    """Fingerprint a QueryResult, taking the ORDER BY decision from its own SQL."""
    return fingerprint(result.rows, ordered=wants_specific_order(sql))
