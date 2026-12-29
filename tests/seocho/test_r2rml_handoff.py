"""Offline checks of the host's release decision. No Ontop installation needed."""

import pytest

from examples.r2rml.replay import Links, RoleMismatch, receiver, replay
from seocho.cli.demo import REVIEWER, warehouse
from seocho.semantic_layer.role_sql import Clarify


def test_same_approval_rechecks_pairs_after_a_view_change() -> None:
    original = receiver(False, None)
    swapped = receiver(True, None)
    # The same shipments and the same sites are present in both replies.
    assert sorted(s for s, _ in original) == sorted(s for s, _ in swapped)
    assert sorted(t for _, t in original) == sorted(t for _, t in swapped)
    assert set(original) != set(swapped)

    with warehouse() as (db, _, key, router):
        first = replay(db, router, key, lambda: original)
        assert first.route == "confirmed_sql"
        assert first.rows == (("east", 30),)
        with pytest.raises(RoleMismatch):
            replay(db, router, key, lambda: swapped)
        restored = replay(db, router, key, lambda: original[::-1])
        assert restored.rows == first.rows


def test_missing_and_duplicate_pairs_stop_before_aggregation() -> None:
    links = receiver(False, None)
    with warehouse() as (db, _, key, router):
        statements: list[str] = []
        db.set_trace_callback(statements.append)
        for bad in ([], links[:1], links + links[:1], links[:1] * 2):
            with pytest.raises(RoleMismatch):
                replay(db, router, key, lambda bad=bad: bad)
        assert not any("SUM(" in sql.upper() for sql in statements)


def test_matching_links_cannot_restore_a_withdrawn_review() -> None:
    with warehouse() as (db, memory, key, router):

        def withdraw_during_read() -> Links:
            memory.withdraw(REVIEWER, key)
            return receiver(False, None)

        with pytest.raises(Clarify, match="not current"):
            replay(db, router, key, withdraw_during_read)
        assert key not in memory.records
