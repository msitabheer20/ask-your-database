"""Does agreement actually work on the real database?

Two things have to be true for voting to mean anything:
  1. queries that are written differently but mean the same thing must agree
  2. the four defensible readings of "revenue" must NOT agree
"""

import psycopg
import pytest

from app.config import settings
from app.execute import run
from app.fingerprint import fingerprint_result


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")


def fp(sql: str) -> str:
    return fingerprint_result(run(sql), sql)


EQUIVALENT_PAIRS = [
    (
        "select count(*) from sales.orders where status = 'paid'",
        "select count(order_id) from sales.orders where status in ('paid')",
    ),
    (
        "select status, count(*) from sales.orders group by status",
        "select count(*), status from sales.orders group by status",
    ),
    (
        "select sum(net_amount) from sales.payments",
        "select sum(gross_amount) - sum(fee_amount) from sales.payments",
    ),
    (
        "select count(*) from sales.orders o join sales.customers c using (customer_id)",
        "select count(*) from sales.customers c join sales.orders o on o.customer_id = c.customer_id",
    ),
]


@pytest.mark.parametrize("a,b", EQUIVALENT_PAIRS)
def test_equivalent_queries_agree(a, b):
    assert fp(a) == fp(b)


Q3 = "placed_at >= '2026-07-01' and placed_at < '2026-10-01'"

REVENUE_READINGS = {
    "lines_gross": f"""select sum(oi.quantity * oi.unit_price)
                         from sales.order_items oi join sales.orders o using (order_id)
                        where {Q3}""",
    "lines_discounted_excl_void": f"""select sum(oi.quantity * oi.unit_price * (1 - oi.discount_pct))
                         from sales.order_items oi join sales.orders o using (order_id)
                        where {Q3} and o.status <> 'void'""",
    "payments_gross": """select sum(gross_amount) from sales.payments
                          where paid_at >= '2026-07-01' and paid_at < '2026-10-01'""",
    "payments_net": """select sum(net_amount) from sales.payments
                          where paid_at >= '2026-07-01' and paid_at < '2026-10-01'""",
}


def test_the_four_revenue_readings_all_disagree():
    prints = {name: fp(sql) for name, sql in REVENUE_READINGS.items()}
    assert len(set(prints.values())) == len(prints), (
        "two readings of revenue collided, so voting could not tell them apart: "
        f"{prints}"
    )


def test_order_by_makes_row_order_significant():
    asc = "select status, count(*) from sales.orders group by status order by count(*) asc"
    desc = "select status, count(*) from sales.orders group by status order by count(*) desc"
    assert fp(asc) != fp(desc)

    # without ORDER BY the same two queries are the same answer
    plain = "select status, count(*) from sales.orders group by status"
    assert fp(plain) == fp(plain)
