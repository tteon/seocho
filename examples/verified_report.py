"""Inspect the routes and usage of the offline warehouse from seocho demo."""

from seocho.cli.demo import DATA, OUTPUT, READER, REPORT, warehouse
from seocho.semantic_layer.interactive_sql import PendingSQL, Turn
from seocho.semantic_layer.reviewed_turn import confirmation_ref, run_reviewed_turn
from seocho.semantic_layer.sql_router import Confirmed
from seocho.semantic_layer.verified_sql import Change


def main() -> None:
    with warehouse() as (db, _, key, router):
        original = router.run(READER, db, DATA, OUTPUT, plan=REPORT)
        revised = router.run(
            READER,
            db,
            DATA,
            OUTPUT,
            previous=key,
            changes=(Change("year", 2024, 2025),),
        )
        turn = Turn(
            READER,
            "request-2",
            "first",
            DATA.dataset_id,
            DATA.catalog.version,
            router.policy(READER).version,
        )
        issues = ("site-role",)
        slot = PendingSQL(turn, issues)
        view = router.preview(READER, db, DATA, OUTPUT, previous=key)
        # Scripted host decision after showing the origin role to the reader.
        slot.confirm(
            turn,
            issues[0],
            evidence_ref=confirmation_ref(turn, issues[0], view),
            preserves_draft=False,
        )
        checked = run_reviewed_turn(
            slot,
            turn,
            router,
            db,
            DATA,
            OUTPUT,
            confirmed=Confirmed(view, REPORT),
            issues=issues,
            turns_left=1,
            tools_left=1,
            can_submit=True,
        )
        for report in (original, revised, checked):
            print(report.route, report.rows, report.usage)


if __name__ == "__main__":
    main()
