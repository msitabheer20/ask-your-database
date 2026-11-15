"""Integration tests. These need the database up (docker compose up -d)."""

import psycopg
import pytest

from app.config import settings
from app.execute import CostTooHigh, ExecutionError, run


def db_up() -> bool:
    try:
        with psycopg.connect(settings.database_url, connect_timeout=3):
            return True
    except psycopg.Error:
        return False


pytestmark = pytest.mark.skipif(not db_up(), reason="database not running")


def test_runs_an_aggregate():
    r = run("select count(*) as n from sales.orders")
    assert r.rows == [(20000,)]
    assert r.columns == ["n"]
    assert r.cost > 0
    assert r.elapsed_ms >= 0


def test_refuses_a_cross_join_before_running_it():
    with pytest.raises(CostTooHigh) as e:
        run("select count(*) from sales.orders a cross join sales.orders b")
    assert "above the ceiling" in str(e.value)


def test_truncates_at_max_rows():
    r = run("select order_id from sales.orders", max_rows=10)
    assert r.row_count == 10
    assert r.truncated is True


def test_does_not_flag_truncation_when_everything_fits():
    r = run("select region_id from sales.regions", max_rows=10)
    assert r.row_count == 6
    assert r.truncated is False


def test_reports_postgres_error_for_bad_column():
    with pytest.raises(ExecutionError, match="revenue"):
        run("select revenue from sales.orders")


@pytest.mark.parametrize(
    "sql,blocked_by",
    [
        # role holds SELECT only, so the privilege check fires first
        ("delete from sales.orders where order_id = 1", "permission denied"),
        ("update sales.orders set status = 'paid'", "permission denied"),
        # EXPLAIN only wraps SELECT/INSERT/UPDATE/DELETE, so DDL cannot even
        # reach the planner
        ("drop table sales.orders", "syntax error"),
        ("create table evil (x int)", "syntax error"),
    ],
)
def test_cannot_write_even_if_the_guard_is_bypassed(sql, blocked_by):
    # execute.run is deliberately not guarded. The database has to stop this on
    # its own, and it does, by more than one mechanism.
    with pytest.raises(ExecutionError, match=blocked_by):
        run(sql)
