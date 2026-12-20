"""Synthetic cumulative catalogue observations. No model or DB required."""

from dataclasses import replace

import pytest

from seocho.eval.retrieval import (
    Coverage,
    Episode,
    Retrieval,
    Table,
    capture_catalog,
    coverage,
)

CASE = Episode("team", "test", "one", "ordinary", 1)
A = Table("shop", "sales", "orders")
B = Table("shop", "sales", "accounts")
C = Table("shop", "legacy", "accounts")
REQUIRED = frozenset({A, B})
FIRST = Retrieval(CASE, 1, frozenset({A}), frozenset({A}), (A, B))
SECOND = Retrieval(CASE, 2, REQUIRED, frozenset({A}), (C,))
THIRD = Retrieval(CASE, 3, REQUIRED, REQUIRED, (B,))


def score(*turns: Retrieval | None) -> Coverage:
    return coverage(CASE, turns, expected_calls=len(turns), accepted=[REQUIRED])


def test_visibility_can_precede_a_full_block() -> None:
    assert score(FIRST) == Coverage("not_shown")
    assert score(FIRST, SECOND) == Coverage("shown_only", 2)
    assert score(FIRST, SECOND, THIRD) == Coverage("full", 2, 3)
    # Missing ranked input cannot support an attribution to ranking.
    assert score(replace(FIRST, candidates=None)) == Coverage("not_shown")
    assert score(replace(FIRST, candidates=(A, C))) == Coverage("outside_candidates")


def test_no_call_missing_capture_and_no_label_are_distinct() -> None:
    assert score() == Coverage("no_retrieval")
    assert coverage(CASE, [], expected_calls=None, accepted=[REQUIRED]) == Coverage(
        "unknown"
    )
    assert coverage(CASE, [FIRST], expected_calls=2, accepted=[REQUIRED]) == Coverage(
        "unknown"
    )
    assert coverage(CASE, [FIRST], expected_calls=1, accepted=[]) == Coverage(
        "unlabeled"
    )
    with pytest.raises(ValueError):
        coverage(CASE, [], expected_calls=0, accepted=[frozenset()])


def test_alternatives_cannot_be_spliced_together() -> None:
    other = frozenset({C, Table("shop", "legacy", "orders")})
    mixed = frozenset({A, C})
    turn = Retrieval(CASE, 1, mixed, mixed)
    assert coverage(
        CASE, [turn], expected_calls=1, accepted=[REQUIRED, other]
    ) == Coverage("not_shown")
    assert coverage(
        CASE, [turn], expected_calls=1, accepted=[other, mixed]
    ) == Coverage("full", 1, 1)
    assert coverage(
        CASE,
        [turn],
        expected_calls=1,
        accepted=[frozenset({A._replace(database="archive")})],
    ) == Coverage("not_shown")


@pytest.mark.parametrize(
    "other",
    [
        CASE._replace(workspace="outside"),
        CASE._replace(run="x"),
        CASE._replace(case="two"),
        CASE._replace(arm="graph"),
        CASE._replace(repeat=2),
    ],
)
def test_no_cross_episode_joins(other: Episode) -> None:
    assert score(FIRST, replace(SECOND, episode=other)) == Coverage("unknown")


def test_broken_sequence_is_unknown_even_after_success() -> None:
    assert score(FIRST, None) == Coverage("unknown")
    assert score(FIRST, THIRD) == Coverage("unknown")
    assert score(FIRST, FIRST) == Coverage("unknown")
    assert score(FIRST, SECOND, THIRD, replace(SECOND, ordinal=4)) == Coverage(
        "unknown"
    )
    assert score(FIRST, replace(SECOND, shown=frozenset())) == Coverage("unknown")


def test_snapshot_does_not_retain_mutable_context_or_payloads() -> None:
    shown = {("sales", "orders")}
    seen = [
        {
            "database_name": "shop",
            "schema_name": "Sales",
            "name": "ORDERS",
            "description": "private",
        }
    ]
    ranked = [A, B]
    snap = capture_catalog(
        CASE, 1, database="shop", shown=shown, seen=seen, candidates=ranked
    )
    shown.clear()
    seen.clear()
    ranked.clear()
    assert snap == FIRST
    assert score(snap) == Coverage("not_shown")


def test_ambiguous_scope_or_inconsistent_view_is_not_a_miss() -> None:
    assert capture_catalog(CASE, 1, database=None, shown=set(), seen=[]) is None
    assert (
        capture_catalog(CASE, 1, database="shop", shown={("", "orders")}, seen=[])
        is None
    )
    for db in ["shop", "archive", None]:
        seen = [{"database_name": db, "schema_name": "sales", "name": "accounts"}]
        assert (
            capture_catalog(
                CASE, 1, database="shop", shown={("sales", "orders")}, seen=seen
            )
            is None
        )


def test_missing_episode_identity_and_wrong_database_are_unknown() -> None:
    key = CASE._replace(run="")
    assert coverage(key, [], expected_calls=0, accepted=[REQUIRED]) == Coverage(
        "unknown"
    )
    other = A._replace(database="outside")
    assert (
        capture_catalog(
            CASE, 1, database="shop", shown=set(), seen=[], candidates=[other]
        )
        is None
    )
    seen = [{"database_name": "outside", "schema_name": "sales", "name": "orders"}]
    assert (
        capture_catalog(
            CASE, 1, database="shop", shown={("sales", "orders")}, seen=seen
        )
        is None
    )
