"""Reads the live schema and renders it as compact text.

Two consumers later: the retriever embeds one block per table to pick the
relevant few, and the drafter gets those blocks in its prompt.

Column value lists come from pg_stats, which postgres already maintains, so
knowing that status is one of paid/pending/void/refunded costs no extra scan.
That one line is what stops a model inventing status = 'completed'.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .db import admin_cursor

# Only enumerate values for columns where a list is meaningful. Enumerating
# region_id as "1,2,3,4,5,6" is noise; enumerating segment is not.
# Booleans are excluded: "one of: f, t" tells a model nothing it did not know.
ENUMERABLE_TYPES = ("text", "character varying", "character")
MAX_ENUM_VALUES = 25


@dataclass
class Column:
    name: str
    data_type: str
    nullable: bool
    is_primary_key: bool = False
    references: str | None = None
    values: list[str] = field(default_factory=list)


@dataclass
class Table:
    name: str
    columns: list[Column]
    row_estimate: int = 0

    def render(self) -> str:
        head = f"{self.name} ({self.row_estimate:,} rows)"
        width = max((len(c.name) for c in self.columns), default=0)
        type_width = max((len(c.data_type) for c in self.columns), default=0)
        lines = [head]
        for c in self.columns:
            notes = []
            if c.is_primary_key:
                notes.append("pk")
            if c.references:
                notes.append(f"-> {c.references}")
            if c.nullable:
                notes.append("null")
            if c.values:
                notes.append("one of: " + ", ".join(c.values))
            tail = ("  " + "  ".join(notes)) if notes else ""
            lines.append(f"  {c.name:<{width}}  {c.data_type:<{type_width}}{tail}".rstrip())
        return "\n".join(lines)


@dataclass
class Catalog:
    schema: str
    tables: list[Table]

    def table(self, name: str) -> Table | None:
        return next((t for t in self.tables if t.name == name), None)

    @property
    def table_names(self) -> set[str]:
        return {t.name for t in self.tables}

    def has_column(self, table: str, column: str) -> bool:
        t = self.table(table)
        return t is not None and any(c.name == column for c in t.columns)

    def to_text(self) -> str:
        return "\n\n".join(t.render() for t in self.tables)


_COLUMNS = """
select c.relname, a.attname, format_type(a.atttypid, a.atttypmod), not a.attnotnull, a.attnum
  from pg_attribute a
  join pg_class c on c.oid = a.attrelid
  join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = %s and c.relkind = 'r' and a.attnum > 0 and not a.attisdropped
 order by c.relname, a.attnum
"""

_ROW_ESTIMATES = """
select c.relname, c.reltuples::bigint
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
 where n.nspname = %s and c.relkind = 'r'
"""

_PRIMARY_KEYS = """
select c.relname, a.attname
  from pg_constraint con
  join pg_class c on c.oid = con.conrelid
  join pg_namespace n on n.oid = c.relnamespace
  join unnest(con.conkey) as k(attnum) on true
  join pg_attribute a on a.attrelid = c.oid and a.attnum = k.attnum
 where con.contype = 'p' and n.nspname = %s
"""

_FOREIGN_KEYS = """
select c.relname, a.attname, fc.relname, fa.attname
  from pg_constraint con
  join pg_class c on c.oid = con.conrelid
  join pg_namespace n on n.oid = c.relnamespace
  join pg_class fc on fc.oid = con.confrelid
  join generate_subscripts(con.conkey, 1) as i on true
  join pg_attribute a on a.attrelid = c.oid and a.attnum = con.conkey[i]
  join pg_attribute fa on fa.attrelid = fc.oid and fa.attnum = con.confkey[i]
 where con.contype = 'f' and n.nspname = %s
"""

_VALUE_LISTS = """
select tablename, attname, most_common_vals::text::text[]
  from pg_stats
 where schemaname = %s and n_distinct between 1 and %s and most_common_vals is not null
"""


def introspect(schema: str = "sales") -> Catalog:
    with admin_cursor() as cur:
        cur.execute(_COLUMNS, (schema,))
        raw_columns = cur.fetchall()

        cur.execute(_ROW_ESTIMATES, (schema,))
        estimates = dict(cur.fetchall())

        cur.execute(_PRIMARY_KEYS, (schema,))
        primary_keys = {(t, c) for t, c in cur.fetchall()}

        cur.execute(_FOREIGN_KEYS, (schema,))
        references = {(t, c): f"{ft}.{fc}" for t, c, ft, fc in cur.fetchall()}

        cur.execute(_VALUE_LISTS, (schema, MAX_ENUM_VALUES))
        value_lists = {(t, c): v for t, c, v in cur.fetchall()}

    by_table: dict[str, list[Column]] = {}
    for table, name, data_type, nullable, _ in raw_columns:
        values: list[str] = []
        if data_type in ENUMERABLE_TYPES:
            values = sorted(value_lists.get((table, name)) or [])
        by_table.setdefault(table, []).append(
            Column(
                name=name,
                data_type=data_type,
                nullable=nullable,
                is_primary_key=(table, name) in primary_keys,
                references=references.get((table, name)),
                values=values,
            )
        )

    tables = [
        Table(name=name, columns=cols, row_estimate=max(estimates.get(name, 0), 0))
        for name, cols in sorted(by_table.items())
    ]
    return Catalog(schema=schema, tables=tables)


if __name__ == "__main__":
    print(introspect().to_text())
