"""Integration tests. Need the database up."""

import psycopg
import pytest

from app.config import settings
from app.introspect import introspect


def db_up() -> bool:
    try:
        with psycopg.connect(settings.admin_database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")


@pytest.fixture(scope="module")
def catalog():
    return introspect()


def test_finds_every_table(catalog):
    assert catalog.table_names == {
        "regions",
        "customers",
        "sales_reps",
        "categories",
        "products",
        "orders",
        "order_items",
        "payments",
        "refunds",
    }


def test_reports_row_estimates(catalog):
    # reltuples is an estimate, so allow slack rather than asserting 20000
    assert catalog.table("orders").row_estimate > 15000
    assert catalog.table("regions").row_estimate == 6


def test_marks_primary_keys(catalog):
    orders = catalog.table("orders")
    pks = [c.name for c in orders.columns if c.is_primary_key]
    assert pks == ["order_id"]


def test_finds_composite_primary_key(catalog):
    items = catalog.table("order_items")
    pks = sorted(c.name for c in items.columns if c.is_primary_key)
    assert pks == ["line_no", "order_id"]


def test_records_foreign_keys(catalog):
    orders = catalog.table("orders")
    refs = {c.name: c.references for c in orders.columns if c.references}
    assert refs == {"customer_id": "customers.customer_id", "rep_id": "sales_reps.rep_id"}


def test_marks_nullable_columns(catalog):
    orders = catalog.table("orders")
    nullable = {c.name for c in orders.columns if c.nullable}
    assert "shipped_at" in nullable
    assert "placed_at" not in nullable


def test_enumerates_low_cardinality_text(catalog):
    status = next(c for c in catalog.table("orders").columns if c.name == "status")
    assert status.values == ["paid", "pending", "refunded", "void"]


def test_does_not_enumerate_booleans(catalog):
    flag = next(c for c in catalog.table("products").columns if c.name == "discontinued")
    assert flag.values == []


def test_does_not_enumerate_high_cardinality_text(catalog):
    name = next(c for c in catalog.table("customers").columns if c.name == "company_name")
    assert name.values == []


def test_render_is_compact_and_has_no_trailing_whitespace(catalog):
    text = catalog.to_text()
    assert "orders (20,000 rows)" in text
    assert "one of: paid, pending, refunded, void" in text
    assert "-> customers.customer_id" in text
    assert not any(line != line.rstrip() for line in text.splitlines()), "trailing whitespace"


def test_whole_catalog_is_small_enough_to_prompt_with(catalog):
    # the point of rendering compactly: the entire schema is a few hundred tokens
    assert len(catalog.to_text()) < 4000
