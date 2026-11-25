"""Loads and validates the semantic layer.

The YAML in semantic/ is the business truth. This module turns it into typed
objects, refuses to load it if it is self contradictory, and can check every
table and column it mentions against the live database, so a typo here fails
loudly instead of quietly producing a plausible wrong number.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import sqlglot
import yaml
from pydantic import BaseModel, ConfigDict, Field
from sqlglot import exp

SEMANTIC_DIR = Path(__file__).resolve().parents[2] / "semantic"
DIALECT = "postgres"


class SemanticError(Exception):
    """The semantic layer is invalid. Never raised at question time."""


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    description: str
    sql: str
    filters: list[str] = Field(default_factory=list)
    date_column: str | None = None
    synonyms: list[str] = Field(default_factory=list)
    notes: str | None = None


class Dimension(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sql: str
    synonyms: list[str] = Field(default_factory=list)


class Join(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    source: str = Field(alias="from")
    to: str
    condition: str
    cardinality: Literal["one_to_one", "many_to_one", "one_to_many", "many_to_many"]
    notes: str | None = None


class Hazard(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tables: list[str]
    problem: str
    fix: str | None = None


class Ambiguity(BaseModel):
    """Words that rank or judge without saying by what measure.

    A hazard is a wrong number the SQL can be caught producing. This is the
    other kind: SQL that is perfectly correct for a reading of the question
    nobody chose. There is nothing in the query to inspect, so the check has
    to happen on the words.
    """

    model_config = ConfigDict(extra="forbid")

    terms: list[str]
    asks: str
    offer: list[str] = Field(default_factory=list)


def names_phrase(text: str, phrase: str) -> bool:
    """True if phrase occurs in text as whole words.

    Whole words matter both ways round: "sales" should not be found inside
    "salespeople", and "top" should not be found inside "stopped".
    """
    haystack = " ".join((text or "").lower().split())
    needle = " ".join((phrase or "").lower().split())
    if not haystack or not needle:
        return False
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def _columns_in(snippet: str) -> set[tuple[str, str]]:
    """Table/column pairs referenced by a SQL fragment."""
    try:
        tree = sqlglot.parse_one(snippet, dialect=DIALECT)
    except sqlglot.ParseError as e:
        raise SemanticError(f"cannot parse SQL fragment {snippet!r}: {e}") from e
    if tree is None:
        raise SemanticError(f"empty SQL fragment {snippet!r}")
    return {(c.table, c.name) for c in tree.find_all(exp.Column)}


class SemanticLayer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int
    metrics: dict[str, Metric]
    dimensions: dict[str, Dimension]
    joins: list[Join] = Field(default_factory=list)
    hazards: list[Hazard] = Field(default_factory=list)
    ambiguous: list[Ambiguity] = Field(default_factory=list)

    # ---- lookup -----------------------------------------------------------

    def resolve(self, term: str) -> tuple[str, Metric | Dimension] | None:
        """Find a metric or dimension by name or synonym. Case insensitive."""
        needle = " ".join((term or "").lower().split())
        if not needle:
            return None
        for name, item in {**self.metrics, **self.dimensions}.items():
            if needle == name.lower().replace("_", " ") or needle == name.lower():
                return name, item
            if any(needle == s.lower() for s in item.synonyms):
                return name, item
        return None

    def mentions_metrics(self, text: str) -> list[str]:
        """Which metrics the text names, by metric name or declared synonym.

        Dimensions deliberately do not count. "best customer" names the thing
        being ranked, not the measure it is ranked by, so finding "customer"
        here must not make the question look answerable.
        """
        found: list[str] = []
        for name, metric in self.metrics.items():
            phrases = {name, name.replace("_", " "), *metric.synonyms}
            if any(names_phrase(text, p) for p in phrases):
                found.append(name)
        return found

    def tables_used(self) -> set[str]:
        tables: set[str] = set()
        for name, metric in self.metrics.items():
            for snippet in [metric.sql, *metric.filters]:
                tables |= {t for t, _ in _columns_in(snippet) if t}
            if metric.date_column:
                tables.add(metric.date_column.split(".")[0])
        for dim in self.dimensions.values():
            tables |= {t for t, _ in _columns_in(dim.sql) if t}
        return tables

    # ---- validation -------------------------------------------------------

    def check_self_consistency(self) -> None:
        seen: dict[str, str] = {}
        for name, item in {**self.metrics, **self.dimensions}.items():
            if not name.replace("_", "").isalnum() or name != name.lower():
                raise SemanticError(f"{name!r} should be a lowercase identifier")
            for synonym in [*item.synonyms, name.replace("_", " ")]:
                key = synonym.lower()
                if key in seen and seen[key] != name:
                    raise SemanticError(
                        f"synonym {synonym!r} points at both {seen[key]!r} and {name!r}"
                    )
                seen[key] = name

        for entry in self.ambiguous:
            if not entry.terms:
                raise SemanticError("an ambiguous entry declares no terms")
            for term in entry.terms:
                key = term.lower()
                if key in seen:
                    raise SemanticError(
                        f"{term!r} is declared ambiguous but is also a name or "
                        f"synonym of {seen[key]!r}; it cannot be both"
                    )
            for name in entry.offer:
                if name not in self.metrics:
                    raise SemanticError(
                        f"ambiguous entry offers {name!r}, which is not a metric"
                    )

        for metric in self.metrics.values():
            _columns_in(metric.sql)
            for f in metric.filters:
                _columns_in(f)
            if metric.date_column and metric.date_column.count(".") != 1:
                raise SemanticError(
                    f"date_column {metric.date_column!r} must be table.column"
                )

    def check_against(self, catalog) -> list[str]:
        """Compare every reference against the live schema. Returns problems."""
        problems: list[str] = []

        def check(snippet: str, where: str) -> None:
            for table, column in sorted(_columns_in(snippet)):
                if not table:
                    problems.append(f"{where}: column {column!r} is not table-qualified")
                elif table not in catalog.table_names:
                    problems.append(f"{where}: table {table!r} does not exist")
                elif not catalog.has_column(table, column):
                    problems.append(f"{where}: {table} has no column {column!r}")

        for name, metric in self.metrics.items():
            check(metric.sql, f"metric {name}.sql")
            for i, f in enumerate(metric.filters):
                check(f, f"metric {name}.filters[{i}]")
            if metric.date_column:
                table, _, column = metric.date_column.partition(".")
                if table not in catalog.table_names:
                    problems.append(f"metric {name}.date_column: no table {table!r}")
                elif not catalog.has_column(table, column):
                    problems.append(f"metric {name}.date_column: {table} has no {column!r}")

        for name, dim in self.dimensions.items():
            check(dim.sql, f"dimension {name}.sql")

        for i, join in enumerate(self.joins):
            for table in (join.source, join.to):
                if table not in catalog.table_names:
                    problems.append(f"joins[{i}]: table {table!r} does not exist")
            check(join.condition, f"joins[{i}].condition")

        for i, hazard in enumerate(self.hazards):
            for table in hazard.tables:
                if table not in catalog.table_names:
                    problems.append(f"hazards[{i}]: table {table!r} does not exist")

        return problems

    # ---- prompting --------------------------------------------------------

    def to_prompt(self) -> str:
        out = ["METRICS (use these definitions, do not invent your own)"]
        for name, m in self.metrics.items():
            out.append(f"\n{name}: {m.description}")
            out.append(f"  sql: {' '.join(m.sql.split())}")
            if m.filters:
                out.append(f"  always filter: {' and '.join(m.filters)}")
            if m.date_column:
                out.append(f"  dated by: {m.date_column}")
            if m.synonyms:
                out.append(f"  also called: {', '.join(m.synonyms)}")
            if m.notes:
                out.append(f"  note: {' '.join(m.notes.split())}")

        out.append("\nDIMENSIONS")
        for name, d in self.dimensions.items():
            also = f"  (also: {', '.join(d.synonyms)})" if d.synonyms else ""
            out.append(f"  {name}: {d.sql}{also}")

        out.append("\nJOINS")
        for j in self.joins:
            note = f"  -- {' '.join(j.notes.split())}" if j.notes else ""
            out.append(f"  {j.source} -> {j.to} on {j.condition}  [{j.cardinality}]{note}")

        out.append("\nKNOWN WAYS TO GET A WRONG NUMBER WITHOUT AN ERROR")
        for h in self.hazards:
            out.append(f"  {', '.join(h.tables)}: {' '.join(h.problem.split())}")
            if h.fix:
                out.append(f"    fix: {' '.join(h.fix.split())}")

        return "\n".join(out)


def load(directory: Path | str = SEMANTIC_DIR) -> SemanticLayer:
    directory = Path(directory)
    metrics_file = directory / "metrics.yaml"
    joins_file = directory / "joins.yaml"

    if not metrics_file.exists():
        raise SemanticError(f"no metrics.yaml in {directory}")

    metrics_doc = yaml.safe_load(metrics_file.read_text()) or {}
    joins_doc = yaml.safe_load(joins_file.read_text()) if joins_file.exists() else {}

    layer = SemanticLayer(
        version=metrics_doc.get("version", 0),
        metrics=metrics_doc.get("metrics", {}),
        dimensions=metrics_doc.get("dimensions", {}),
        joins=(joins_doc or {}).get("joins", []),
        hazards=(joins_doc or {}).get("hazards", []),
        ambiguous=metrics_doc.get("ambiguous", []),
    )
    layer.check_self_consistency()
    return layer


if __name__ == "__main__":
    from .introspect import introspect

    layer = load()
    problems = layer.check_against(introspect())
    print(layer.to_prompt())
    print("\n" + "=" * 70)
    if problems:
        print(f"{len(problems)} PROBLEM(S) against the live schema:")
        for p in problems:
            print(f"  - {p}")
    else:
        print("semantic layer agrees with the live schema")
