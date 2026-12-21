"""Host checks between clarification and the live reviewed SQL route."""

from dataclasses import replace
from typing import Any

import pytest

from seocho.cli.demo import DATA, OUTPUT, READER, REPORT, REVIEWER, policy, warehouse
from seocho.semantic_layer.interactive_sql import PendingSQL, Turn
from seocho.semantic_layer.reviewed_turn import confirmation_ref, run_reviewed_turn
from seocho.semantic_layer.role_sql import Clarify, Edge
from seocho.semantic_layer.sql_router import Budget, Confirmed, Preview, Report, Router
from seocho.semantic_layer.verified_sql import Change

TURN = Turn(READER, "request", "first", "warehouse", "v1", "policy-v1")
ISSUES = ("site-role", "reporting-year")


def approved(preview: Preview) -> PendingSQL:
    slot = PendingSQL(TURN, ISSUES)
    slot.hold(TURN, "SELECT 'untrusted draft'")
    for issue in reversed(ISSUES):
        slot.confirm(
            TURN,
            issue,
            evidence_ref=confirmation_ref(TURN, issue, preview),
            preserves_draft=True,
        )
    return slot


def dispatch(
    slot: PendingSQL, router: Router, db: Any, preview: Preview, **overrides: Any
) -> Report:
    args: dict[str, Any] = dict(
        turn=TURN,
        data=DATA,
        expected=OUTPUT,
        confirmed=Confirmed(preview, REPORT),
        issues=ISSUES,
        turns_left=1,
        tools_left=1,
        can_submit=True,
    )
    return run_reviewed_turn(slot, router=router, db=db, **(args | overrides))


def test_unanswered_and_different_turn_never_reach_router() -> None:
    with warehouse() as (db, _, key, router):
        view = router.preview(READER, db, DATA, OUTPUT, previous=key)
        slot = PendingSQL(TURN, ISSUES)
        slot.hold(TURN, "SELECT 1")
        slot.confirm(
            TURN,
            ISSUES[0],
            evidence_ref=confirmation_ref(TURN, ISSUES[0], view),
            preserves_draft=False,
        )
        seen: list[str] = []
        db.set_trace_callback(seen.append)
        with pytest.raises(Clarify, match="unresolved"):
            dispatch(slot, router, db, view, issues=ISSUES[:1])
        slot.confirm(
            TURN,
            ISSUES[1],
            evidence_ref=confirmation_ref(TURN, ISSUES[1], view),
            preserves_draft=False,
        )
        for diff in (dict(request="other"), dict(phase="next"), dict(scope=REVIEWER)):
            with pytest.raises(Clarify, match="inactive"):
                dispatch(slot, router, db, view, turn=replace(TURN, **diff))
        for bad in (
            dict(issues=()),
            dict(issues=(ISSUES[0],) * 2),
            dict(issues=ISSUES[:1]),
            dict(can_submit=False),
            dict(turns_left=0),
            dict(tools_left=True),
        ):
            with pytest.raises(Clarify):
                dispatch(slot, router, db, view, **bad)
        with pytest.raises(Clarify):
            dispatch(PendingSQL(TURN, ()), router, db, view, issues=())
        assert not seen
        result = dispatch(slot, router, db, view)
        assert result.route == "confirmed_sql" and result.rows == (("east", 200),)
        assert result.usage.memory_reads == 3 and result.usage.model_calls == 0
        with pytest.raises(Clarify, match="inactive"):
            dispatch(slot, router, db, view)


def test_reviewed_edit_cannot_replace_confirmed_preview() -> None:
    with warehouse() as (db, _, key, router):
        view = router.preview(READER, db, DATA, OUTPUT, previous=key)
        edited = router.preview(
            READER,
            db,
            DATA,
            OUTPUT,
            previous=key,
            changes=(Change("year", 2024, 2025),),
        )
        # Both are valid under the same review. The user selected only one.
        assert view.review_id == edited.review_id
        selected = Confirmed(
            edited, replace(REPORT, filters=(("year", 2025), ("segment", "small")))
        )
        with pytest.raises(Clarify, match="selection changed"):
            dispatch(approved(view), router, db, edited, confirmed=selected)
        assert dispatch(
            approved(edited), router, db, edited, confirmed=selected
        ).rows == (("east", 30),)
        for different in (replace(TURN, request="other"), TURN):
            slot = PendingSQL(TURN, ISSUES)
            for issue in ISSUES:
                slot.confirm(
                    TURN,
                    issue,
                    evidence_ref=confirmation_ref(different, ISSUES[0], view),
                    preserves_draft=False,
                )
            with pytest.raises(Clarify, match="selection changed"):
                dispatch(slot, router, db, view)


def test_recheck_grant_role_output_and_revocation_never_fall_back() -> None:
    with warehouse() as (db, memory, key, router):
        view = router.preview(READER, db, DATA, OUTPUT, previous=key)
        edges = {
            **DATA.catalog.edges,
            "origin": Edge("shipments", "destination", "sites", "id"),
        }
        drift = replace(DATA, catalog=replace(DATA.catalog, edges=edges))
        seen: list[str] = []
        db.set_trace_callback(seen.append)

        def changed(scope: Any) -> Any:
            return replace(policy(scope), version="v2")

        with pytest.raises(PermissionError, match="policy changed"):
            dispatch(approved(view), replace(router, policy=changed), db, view)
        with pytest.raises(PermissionError):
            dispatch(
                approved(view),
                router,
                db,
                view,
                data=replace(DATA, workspace_id="other"),
            )
        for bad in (
            dict(data=drift),
            dict(data=replace(DATA, catalog=replace(DATA.catalog, version="v2"))),
            dict(expected=OUTPUT[:1]),
            dict(required_filters=("region",)),
            dict(budget=Budget(memory_reads=2)),
            dict(confirmed=Confirmed(view, replace(REPORT, unit="pallets"))),
        ):
            slot = approved(view)
            with pytest.raises(Clarify):
                dispatch(slot, router, db, view, **bad)
            with pytest.raises(Clarify, match="inactive"):
                slot.remaining(TURN)
        memory.withdraw(REVIEWER, key)
        with pytest.raises(Clarify, match="unavailable"):
            dispatch(approved(view), router, db, view)
        assert not any(
            'FROM main."shipments"' in sql or "untrusted draft" in sql for sql in seen
        )


def test_after_preview_run_against_fresh_data_once() -> None:
    with warehouse() as (db, _, key, router):
        view = router.preview(READER, db, DATA, OUTPUT, previous=key)
        slot = approved(view)
        db.executescript(
            "PRAGMA query_only=OFF; UPDATE shipments SET pieces=140 WHERE id=1; PRAGMA query_only=ON; BEGIN;"
        )
        seen: list[str] = []
        db.set_trace_callback(seen.append)
        assert dispatch(slot, router, db, view).rows == (("east", 240),)
        assert not any("untrusted draft" in sql for sql in seen)
        assert any('FROM main."shipments"' in sql for sql in seen)
