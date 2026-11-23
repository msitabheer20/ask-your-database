"""Static checks on generated SQL, before it is allowed anywhere near the database.

Nothing here talks to postgres. Everything is decided on the parse tree, which
means it is cheap and it is unit testable without a database.

This is defence in depth, not the only defence: the app connects as a role that
cannot write anyway (see db/init/03_readonly_role.sql). The point of this layer is
to fail loudly and early, and to leave a reason we can show the user.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp

DIALECT = "postgres"

# Statement types that are never acceptable. Note exp.Into catches
# "select ... into newtab", which otherwise parses as an ordinary Select, and
# exp.Command catches anything sqlglot could not model (VACUUM, SET ROLE, ...).
FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Merge,
    exp.Copy,
    exp.Grant,
    exp.Set,
    exp.Command,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Use,
    exp.Into,
    exp.Lock,
)

# Functions that read the filesystem, reach the network, stall a worker or change
# session state. None of them have any business in an analytics query.
FORBIDDEN_FUNCTIONS = frozenset(
    {
        "pg_sleep",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_stat_file",
        "pg_ls_dir",
        "pg_reload_conf",
        "pg_terminate_backend",
        "pg_cancel_backend",
        "lo_import",
        "lo_export",
        "dblink",
        "dblink_exec",
        "set_config",
        "query_to_xml",
        "pg_logical_slot_get_changes",
    }
)

DEFAULT_SCHEMA = "sales"


class GuardError(Exception):
    """Raised when generated SQL is rejected. The message is shown to the user."""


@dataclass
class GuardResult:
    sql: str
    notes: list[str] = field(default_factory=list)


def check(
    sql: str,
    *,
    allowed_tables: Collection[str] | None = None,
    max_rows: int = 5000,
    schema: str = DEFAULT_SCHEMA,
) -> GuardResult:
    """Validate and normalise one SQL statement.

    Returns the rewritten SQL, or raises GuardError with a reason.
    """
    sql = (sql or "").strip()
    if not sql:
        raise GuardError("empty query")

    try:
        statements = [s for s in sqlglot.parse(sql, dialect=DIALECT) if s is not None]
    except sqlglot.ParseError as e:
        raise GuardError(f"could not parse as SQL: {e}") from e

    if len(statements) == 0:
        raise GuardError("no statement found")
    if len(statements) > 1:
        # "select 1; drop table orders" — classic stacked query.
        raise GuardError(f"expected one statement, got {len(statements)}")

    tree = statements[0]
    notes: list[str] = []

    if not isinstance(tree, (exp.Select, exp.Union)):
        raise GuardError(f"only SELECT is allowed, got {type(tree).__name__.upper()}")

    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            raise GuardError(f"{type(node).__name__.upper()} is not allowed")

    for func in tree.find_all(exp.Func):
        name = (func.sql_name() or "").lower()
        if isinstance(func, exp.Anonymous):
            name = str(func.this).lower()
        if name in FORBIDDEN_FUNCTIONS:
            raise GuardError(f"function {name}() is not allowed")

    tree = _check_tables(tree, allowed_tables=allowed_tables, schema=schema, notes=notes)
    tree = _enforce_limit(tree, max_rows=max_rows, notes=notes)

    return GuardResult(sql=tree.sql(dialect=DIALECT, pretty=True), notes=notes)


def _check_tables(
    tree: exp.Expression,
    *,
    allowed_tables: Collection[str] | None,
    schema: str,
    notes: list[str],
) -> exp.Expression:
    """Every table must live in the demo schema. Blocks pg_catalog and friends."""
    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    allowed = {t.lower() for t in allowed_tables} if allowed_tables is not None else None

    for table in tree.find_all(exp.Table):
        name = table.name.lower()
        db = (table.db or "").lower()

        if not db and name in cte_names:
            continue  # reference to a CTE declared in this same query

        if not db:
            if allowed is not None and name in allowed:
                table.set("db", exp.to_identifier(schema))
                notes.append(f"qualified {name} as {schema}.{name}")
                continue
            raise GuardError(f"table {name} is not schema-qualified")

        if db != schema:
            # A model that knows the table but guesses the schema is making the
            # same slip as one that omits the schema entirely, and the guard
            # already repairs that. Only ever repoints at the one readable
            # schema, so it cannot widen what a query can reach.
            if allowed is not None and name in allowed:
                table.set("db", exp.to_identifier(schema))
                notes.append(f"moved {db}.{name} to {schema}.{name}")
                continue
            raise GuardError(f"schema {db} is not readable (only {schema} is)")

        if allowed is not None and name not in allowed:
            raise GuardError(f"table {db}.{name} does not exist")

    return tree


def _enforce_limit(tree: exp.Expression, *, max_rows: int, notes: list[str]) -> exp.Expression:
    """Guarantee a row ceiling, whatever the model wrote."""
    limit = tree.args.get("limit")

    if limit is None:
        notes.append(f"added LIMIT {max_rows}")
        return tree.limit(max_rows)

    value = limit.expression
    if not isinstance(value, exp.Literal) or not value.is_int:
        # LIMIT $1, LIMIT ALL, anything non-literal: replace it outright.
        notes.append(f"replaced non-literal LIMIT with {max_rows}")
        return tree.limit(max_rows)

    if int(value.name) > max_rows:
        notes.append(f"lowered LIMIT {value.name} to {max_rows}")
        return tree.limit(max_rows)

    return tree
