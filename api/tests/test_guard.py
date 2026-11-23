import pytest

from app.guard import GuardError, check

TABLES = {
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


def ok(sql, **kw):
    return check(sql, allowed_tables=TABLES, **kw)


# --- things that must get through -------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "select count(*) from sales.orders",
        "select status, count(*) from sales.orders group by status",
        """select c.company_name, sum(p.net_amount)
             from sales.payments p
             join sales.orders o using (order_id)
             join sales.customers c using (customer_id)
            where o.status = 'paid'
            group by c.company_name""",
        "with paid as (select * from sales.orders where status = 'paid') select count(*) from paid",
        "select 1 from sales.orders union select 2 from sales.payments",
        "select * from sales.orders where placed_at > now() - interval '30 days'",
    ],
)
def test_allows_read_only_queries(sql):
    assert ok(sql).sql


# --- things that must not ----------------------------------------------------

@pytest.mark.parametrize(
    "sql",
    [
        "insert into sales.orders (customer_id) values (1)",
        "update sales.orders set status = 'paid'",
        "delete from sales.orders",
        "drop table sales.orders",
        "create table evil (x int)",
        "alter table sales.orders add column x int",
        "truncate sales.orders",
        "grant select on sales.orders to public",
        "copy sales.orders to program 'sh -c whoami'",
        "vacuum full",
        "set role postgres",
        "with t as (select 1) insert into sales.orders select * from t",
    ],
)
def test_rejects_writes_and_commands(sql):
    with pytest.raises(GuardError):
        ok(sql)


def test_rejects_stacked_statements():
    with pytest.raises(GuardError, match="one statement"):
        ok("select count(*) from sales.orders; drop table sales.orders")


def test_rejects_select_into():
    # parses as a plain Select, so it needs its own check
    with pytest.raises(GuardError, match="INTO"):
        ok("select * into evil from sales.orders")


def test_rejects_locking_clause():
    with pytest.raises(GuardError, match="LOCK"):
        ok("select * from sales.orders for update")


@pytest.mark.parametrize(
    "sql",
    [
        "select pg_sleep(60)",
        "select pg_read_file('/etc/passwd')",
        "select set_config('statement_timeout', '0', false)",
        "select * from dblink('host=evil', 'select 1') as t(x int)",
        "select pg_terminate_backend(1)",
    ],
)
def test_rejects_dangerous_functions(sql):
    with pytest.raises(GuardError, match="not allowed"):
        ok(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "select * from pg_catalog.pg_shadow",
        "select * from information_schema.tables",
        "select * from public.secrets",
    ],
)
def test_rejects_other_schemas(sql):
    with pytest.raises(GuardError, match="not readable"):
        ok(sql)


def test_rejects_unknown_table_in_schema():
    with pytest.raises(GuardError, match="does not exist"):
        ok("select * from sales.salaries")


# --- normalisation -----------------------------------------------------------

def test_qualifies_bare_table_name():
    r = ok("select count(*) from orders")
    assert "sales.orders" in r.sql
    assert "qualified orders as sales.orders" in r.notes


def test_rejects_bare_table_when_no_allowlist_given():
    with pytest.raises(GuardError, match="not schema-qualified"):
        check("select count(*) from orders")


def test_adds_missing_limit():
    r = ok("select * from sales.orders", max_rows=100)
    assert "LIMIT 100" in r.sql
    assert "added LIMIT 100" in r.notes


def test_lowers_oversized_limit():
    r = ok("select * from sales.orders limit 999999", max_rows=100)
    assert "LIMIT 100" in r.sql
    assert "lowered LIMIT 999999 to 100" in r.notes


def test_keeps_reasonable_limit():
    r = ok("select * from sales.orders limit 10", max_rows=100)
    assert "LIMIT 10" in r.sql
    assert r.notes == []


def test_replaces_non_literal_limit():
    r = ok("select * from sales.orders limit all", max_rows=100)
    assert "LIMIT 100" in r.sql


@pytest.mark.parametrize("sql", ["", "   ", "not sql at all", "select from"])
def test_rejects_junk(sql):
    with pytest.raises(GuardError):
        ok(sql)


def test_a_wrong_schema_on_a_known_table_is_repaired():
    # Models reach for public.* by habit. The table is real and the repair can
    # only ever point into the one readable schema.
    result = check("select count(*) from public.customers", allowed_tables={"customers"})
    assert "sales.customers" in result.sql
    assert any("moved public.customers" in n for n in result.notes)


def test_a_wrong_schema_on_an_unknown_table_is_still_rejected():
    with pytest.raises(GuardError, match="schema public is not readable"):
        check("select * from public.pg_shadow", allowed_tables={"customers"})


def test_pg_catalog_is_still_blocked():
    with pytest.raises(GuardError, match="not readable"):
        check("select * from pg_catalog.pg_tables", allowed_tables={"customers"})
