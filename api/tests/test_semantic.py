import pytest
import yaml

from app.semantic import SemanticError, SemanticLayer, load


@pytest.fixture(scope="module")
def layer():
    return load()


# --- the real file -----------------------------------------------------------

def test_loads_the_real_layer(layer):
    assert layer.version == 1
    assert "revenue" in layer.metrics
    assert len(layer.metrics) >= 8
    assert len(layer.dimensions) >= 10


def test_every_join_has_a_condition(layer):
    # regression: YAML 1.1 parses a bare "on" key as boolean true, which silently
    # emptied every join condition. The key is "condition" for that reason.
    assert layer.joins
    for join in layer.joins:
        assert "=" in join.condition, f"{join.source}->{join.to} lost its condition"


def test_revenue_is_defined_as_money_received(layer):
    revenue = layer.metrics["revenue"]
    assert revenue.sql == "sum(payments.net_amount)"
    assert "orders.status <> 'void'" in revenue.filters
    assert revenue.date_column == "payments.paid_at"


def test_revenue_and_booked_value_are_different_metrics(layer):
    assert layer.metrics["revenue"].sql != layer.metrics["booked_value"].sql
    assert layer.metrics["revenue"].date_column != layer.metrics["booked_value"].date_column


def test_hazards_are_documented(layer):
    pairs = [set(h.tables) for h in layer.hazards]
    assert {"payments", "order_items"} in pairs, "the fan-out hazard must be recorded"


# --- lookup ------------------------------------------------------------------

@pytest.mark.parametrize(
    "term,expected",
    [
        ("revenue", "revenue"),
        ("Revenue", "revenue"),
        ("turnover", "revenue"),
        ("top line", "revenue"),
        ("  how much did we make  ", "revenue"),
        ("aov", "average_order_value"),
        ("average basket", "average_order_value"),
        ("average order value", "average_order_value"),
        ("order count", "order_count"),
        ("how many orders", "order_count"),
        ("bookings", "booked_value"),
        ("who sold", "rep"),
        ("territory", "region"),
    ],
)
def test_resolves_names_and_synonyms(layer, term, expected):
    found = layer.resolve(term)
    assert found is not None, f"could not resolve {term!r}"
    assert found[0] == expected


@pytest.mark.parametrize("term", ["", "   ", "profit margin", "ebitda", "churn rate"])
def test_unknown_terms_resolve_to_nothing(layer, term):
    assert layer.resolve(term) is None


def test_tables_used_matches_the_warehouse(layer):
    assert layer.tables_used() <= {
        "regions", "customers", "sales_reps", "categories",
        "products", "orders", "order_items", "payments", "refunds",
    }
    assert "payments" in layer.tables_used()


# --- validation --------------------------------------------------------------

def build(metrics, dimensions=None):
    return SemanticLayer(
        version=1, metrics=metrics, dimensions=dimensions or {}, joins=[], hazards=[]
    )


def test_rejects_colliding_synonyms():
    layer = build(
        {
            "revenue": {"label": "R", "description": "d", "sql": "sum(payments.net_amount)",
                        "synonyms": ["sales"]},
            "booked_value": {"label": "B", "description": "d", "sql": "sum(orders.order_id)",
                             "synonyms": ["sales"]},
        }
    )
    with pytest.raises(SemanticError, match="points at both"):
        layer.check_self_consistency()


def test_rejects_uppercase_metric_names():
    layer = build({"Revenue": {"label": "R", "description": "d", "sql": "sum(payments.net_amount)"}})
    with pytest.raises(SemanticError, match="lowercase"):
        layer.check_self_consistency()


def test_rejects_unparseable_sql():
    layer = build({"broken": {"label": "B", "description": "d", "sql": "sum(from where"}})
    with pytest.raises(SemanticError, match="cannot parse"):
        layer.check_self_consistency()


def test_rejects_malformed_date_column():
    layer = build(
        {"m": {"label": "M", "description": "d", "sql": "count(orders.order_id)",
               "date_column": "placed_at"}}
    )
    with pytest.raises(SemanticError, match="table.column"):
        layer.check_self_consistency()


def test_rejects_unknown_yaml_keys():
    with pytest.raises(Exception):
        build({"m": {"label": "M", "description": "d", "sql": "count(1)", "typo_field": 1}})


# --- the real file, checked against the real schema --------------------------

def test_real_layer_agrees_with_live_schema(layer):
    import psycopg

    from app.config import settings
    from app.introspect import introspect

    try:
        with psycopg.connect(settings.admin_database_url, connect_timeout=3):
            pass
    except psycopg.Error:
        pytest.skip("database not running")

    problems = layer.check_against(introspect())
    assert problems == [], f"semantic layer disagrees with the schema: {problems}"


def test_catches_a_typo_against_the_live_schema(layer):
    import psycopg

    from app.config import settings
    from app.introspect import introspect

    try:
        with psycopg.connect(settings.admin_database_url, connect_timeout=3):
            pass
    except psycopg.Error:
        pytest.skip("database not running")

    broken = build(
        {
            "typo": {"label": "T", "description": "d", "sql": "sum(payments.net_ammount)"},
            "ghost": {"label": "G", "description": "d", "sql": "sum(invoices.total)"},
            "bare": {"label": "B", "description": "d", "sql": "sum(net_amount)"},
        }
    )
    problems = broken.check_against(introspect())
    assert any("no column 'net_ammount'" in p for p in problems)
    assert any("table 'invoices' does not exist" in p for p in problems)
    assert any("not table-qualified" in p for p in problems)


# --- prompting ---------------------------------------------------------------

def test_prompt_carries_the_definitions_and_the_hazards(layer):
    text = layer.to_prompt()
    assert "sum(payments.net_amount)" in text
    assert "always filter: orders.status <> 'void'" in text
    assert "dated by: payments.paid_at" in text
    assert "also called:" in text
    assert "WRONG NUMBER" in text
    assert "multiplies every payment" in text


def test_prompt_is_affordable(layer):
    # this goes into five drafting calls per question, so its size is a cost
    text = layer.to_prompt()
    assert len(text) < 8000, f"prompt block is {len(text)} chars"
