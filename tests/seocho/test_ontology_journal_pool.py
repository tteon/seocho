"""Lifecycle and transaction boundaries for the opt-in PostgreSQL pool."""

from contextlib import contextmanager
import os
import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from seocho.memory.agent import PostgresJournal


def test_journal_borrows_once_per_outer_transaction(monkeypatch):
    calls = []
    conn = Mock()

    @contextmanager
    def checkout():
        calls.append("borrow")
        try:
            yield conn
        except BaseException:
            calls.append("rollback")
            raise
        else:
            calls.append("commit")

    check = Mock()
    ready = Mock()

    @contextmanager
    def pool(dsn, **kw):
        assert dsn == "db"
        assert kw == dict(min_size=1, max_size=2, timeout=5, open=False, check=check)
        try:
            yield SimpleNamespace(connection=checkout, wait=ready)
        finally:
            calls.append("close")

    pool.check_connection = check
    monkeypatch.setitem(
        sys.modules, "psycopg_pool", SimpleNamespace(ConnectionPool=pool)
    )
    with PostgresJournal.pooled("db", max_size=2, timeout=5) as journal:
        ready.assert_called_once_with(timeout=5)
        journal.install()
        with pytest.raises(RuntimeError, match="abort"):
            with journal.atomic("a"):
                with journal.atomic("a"):
                    assert journal.conn is conn
                with pytest.raises(PermissionError):
                    with journal.atomic("b"):
                        pytest.fail("crossed workspace")
                raise RuntimeError("abort")
        with journal.atomic("b"):
            assert journal.conn is conn
    assert calls == [
        "borrow",
        "commit",
        "borrow",
        "rollback",
        "borrow",
        "commit",
        "close",
    ]
    locks = [
        c.args[1]
        for c in conn.execute.call_args_list
        if "pg_advisory_xact_lock" in c.args[0]
    ]
    assert locks == [("a",), ("b",)]


def test_journal_pool_does_not_fall_back_when_the_extra_is_missing(monkeypatch):
    monkeypatch.setitem(sys.modules, "psycopg_pool", None)
    with pytest.raises(ImportError, match="postgres"):
        with PostgresJournal.pooled("db"):
            pytest.fail("missing optional dependency")


def test_journal_keeps_direct_connect_as_the_default(monkeypatch):
    from contextlib import nullcontext

    connect = Mock(side_effect=lambda _: nullcontext(Mock()))
    monkeypatch.setitem(sys.modules, "psycopg", SimpleNamespace(connect=connect))
    journal = PostgresJournal("db")
    journal.install()
    with journal.atomic("a"):
        with journal.atomic("a"):
            pass
    connect.assert_called_with("db")
    assert connect.call_count == 2


@pytest.mark.parametrize(
    "dsn,lo,hi", [("  ", 1, 1), ("db", -1, 2), ("db", 0, 0), ("db", 2, 1)]
)
def test_journal_pool_rejects_invalid_configuration(dsn, lo, hi):
    with pytest.raises(ValueError):
        with PostgresJournal.pooled(dsn, min_size=lo, max_size=hi):
            pytest.fail("invalid pool settings")


@pytest.mark.parametrize("timeout", [0, -1, float("nan"), float("inf")])
def test_journal_pool_bounds_wait(timeout):
    with pytest.raises(ValueError):
        with PostgresJournal.pooled("db", timeout=timeout):
            pytest.fail("invalid timeout")


def test_live_pool_restores_session_and_releases_workspace_lock():
    """Opt-in on a dedicated test DB. No application tables required."""
    dsn = os.getenv("SEOCHO_TEST_JOURNAL_DSN")
    if not dsn:
        pytest.skip("requires a dedicated PostgreSQL test DSN")
    import psycopg
    from psycopg_pool import PoolClosed

    with psycopg.connect(dsn) as observer:
        with PostgresJournal.pooled(dsn, max_size=1, timeout=5) as journal:
            with journal.atomic("first"):
                conn = journal.conn
                pid = conn.info.backend_pid
                assert conn.execute("SHOW search_path").fetchone() == (
                    "seocho_ontology_agent",
                )
                lock = "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,42))"
                assert observer.execute(lock, ("first",)).fetchone() == (False,)
            assert observer.execute(lock, ("first",)).fetchone() == (True,)
            with pytest.raises(RuntimeError, match="abort"):
                with journal.atomic("second"):
                    assert journal.conn.info.backend_pid == pid
                    raise RuntimeError("abort")
            assert observer.execute(lock, ("second",)).fetchone() == (True,)
            with journal._connect() as conn:
                assert conn.info.backend_pid == pid
                assert (
                    conn.execute("SHOW search_path").fetchone()
                    == observer.execute("SHOW search_path").fetchone()
                )
        with pytest.raises(PoolClosed):
            with journal.atomic("third"):
                pytest.fail("closed pool fell back to direct connect")
