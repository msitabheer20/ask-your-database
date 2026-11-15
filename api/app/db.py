from contextlib import contextmanager

import psycopg

from .config import settings


@contextmanager
def read_only_cursor():
    """Cursor on the read-only role. This is the only way generated SQL runs."""
    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            yield cur


@contextmanager
def admin_cursor():
    """Owner role. Introspection only, never generated SQL."""
    with psycopg.connect(settings.admin_database_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            yield cur
