from datetime import date

import psycopg
import pytest

from app.compile import CompileError, compile_request
from app.config import settings
from app.semantic import load


@pytest.fixture(scope="module")
def layer():
    return load()


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


# --- building SQL (no database needed) --------------------------------------

def test_compiles_a_bare_metric(layer):
    c = compile_request(layer, "revenue")
    assert "SUM(payments.net_amount)" in c.sql
    assert "sales.payments" in c.sql
    assert "LIMIT" in c.sql


def test_applies_the_metric_filter_without_being_asked(layer):
    c = compile_request(layer, "revenue")
    assert "orders.status <> 'void'" in c.sql


def test_resolves_a_synonym(layer):
    assert compile_request(layer, "turnover").metric == "revenue"
    assert compile_request(layer, "how much did we make").metric == "revenue"


def test_joins_transitively_to_a_distant_dimension(layer):
    c = compile_request(layer, "revenue", dimension="region")
    assert c.tables == ["payments", "orders", "customers", "regions"]
    assert "GROUP BY" in c.sql


def test_dates_use_the_metric_date_column_not_the_order_date(layer):
    revenue = compile_request(layer, "revenue", start=date(2026, 7, 1))
    booked = compile_request(layer, "booked_value", start=date(2026, 7, 1))
    assert "payments.paid_at >= '2026-07-01'" in revenue.sql
    assert "orders.placed_at >= '2026-07-01'" in booked.sql


def test_refuses_dates_when_the_metric_has_none(layer):
    with pytest.raises(CompileError, match="no date column"):
        compile_request(layer, "active_customers", start=date(2026, 1, 1))


def test_refuses_the_fan_out_join(layer):
    with pytest.raises(CompileError, match="refusing to join"):
        compile_request(layer, "revenue", dimension="category")


def test_the_refusal_explains_the_fix(layer):
    with pytest.raises(CompileError, match="Aggregate one side in a subquery"):
        compile_request(layer, "revenue", dimension="product")


def test_booked_value_by_category_is_fine(layer):
    c = compile_request(layer, "booked_value", dimension="category")
    assert "categories.category_name" in c.sql


@pytest.mark.parametrize("name", ["profit", "ebitda", ""])
def test_refuses_unknown_metrics(layer, name):
    with pytest.raises(CompileError, match="no metric"):
        compile_request(layer, name)


def test_refuses_unknown_dimension(layer):
    with pytest.raises(CompileError, match="no dimension"):
        compile_request(layer, "revenue", dimension="weather")


def test_refuses_a_dimension_used_as_a_metric(layer):
    with pytest.raises(CompileError, match="is a dimension, not a metric"):
        compile_request(layer, "region")


def test_refuses_a_metric_used_as_a_dimension(layer):
    with pytest.raises(CompileError, match="is a metric, not a dimension"):
        compile_request(layer, "revenue", dimension="order_count")


def test_records_lineage(layer):
    c = compile_request(layer, "revenue", dimension="region", start=date(2026, 7, 1))
    joined = " | ".join(c.definitions_used)
    assert "metric revenue = sum(payments.net_amount)" in joined
    assert "dimension region = regions.region_name" in joined
    assert "filter from revenue: orders.status <> 'void'" in joined
    assert any("dated by payments.paid_at" in n for n in c.notes)


def test_output_is_already_guarded(layer):
    # compile_request runs its own output through guard.check, so a LIMIT is
    # present and tables are schema-qualified
    c = compile_request(layer, "order_count", max_rows=123)
    assert "LIMIT 123" in c.sql
    assert "sales.orders" in c.sql


# --- against the real database ----------------------------------------------

integration = pytest.mark.skipif(not db_up(), reason="database not running")


@integration
def test_compiled_revenue_matches_a_hand_written_query(layer):
    from app.execute import run

    c = compile_request(layer, "revenue", start=date(2026, 7, 1), end=date(2026, 10, 1))
    compiled = run(c.sql).rows[0][0]
    hand = run(
        """select sum(p.net_amount) from sales.payments p
             join sales.orders o using (order_id)
            where o.status <> 'void'
              and p.paid_at >= '2026-07-01' and p.paid_at < '2026-10-01'"""
    ).rows[0][0]
    assert compiled == hand


@integration
def test_compiled_order_count_matches_a_hand_written_query(layer):
    from app.execute import run

    c = compile_request(layer, "order_count")
    compiled = run(c.sql).rows[0][0]
    hand = run("select count(*) from sales.orders where status <> 'void'").rows[0][0]
    assert compiled == hand


@integration
def test_active_customers_excludes_churned(layer):
    from app.execute import run

    c = compile_request(layer, "active_customers")
    active = run(c.sql).rows[0][0]
    everyone = run("select count(*) from sales.customers").rows[0][0]
    assert 0 < active < everyone


@integration
@pytest.mark.parametrize(
    "metric",
    ["revenue", "booked_value", "gross_payments", "refunded_amount",
     "order_count", "average_order_value", "active_customers", "discount_given"],
)
def test_every_metric_in_the_yaml_actually_runs(layer, metric):
    from app.execute import run

    result = run(compile_request(layer, metric).sql)
    assert result.row_count == 1
    assert result.rows[0][0] is not None


@integration
@pytest.mark.parametrize("dimension", ["region", "segment", "channel", "customer", "rep"])
def test_revenue_breaks_down_by_every_customer_side_dimension(layer, dimension):
    from app.execute import run

    result = run(compile_request(layer, "revenue", dimension=dimension).sql)
    assert result.row_count >= 1


@integration
def test_a_breakdown_sums_back_to_the_total(layer):
    from app.execute import run

    total = run(compile_request(layer, "revenue").sql).rows[0][0]
    by_region = run(compile_request(layer, "revenue", dimension="region").sql).rows
    assert sum(r[1] for r in by_region) == total
