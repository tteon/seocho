"""Compare identical rows under two SQLite filter definitions."""

import runpy
from dataclasses import replace
from pathlib import Path

import pytest

from seocho.cli.demo import DATA, OUTPUT, READER, warehouse
from seocho.memory.agent.types import Access
from seocho.semantic_layer.report_paths import Column, Lookup
from seocho.semantic_layer.role_sql import Clarify

demo = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "examples/agent_memory/report_schema.py")
)
SavedReport, schema_stamp, refreshed = (
    demo["SavedReport"],
    demo["schema_stamp"],
    demo["refreshed"],
)


def test_refresh_keeps_new_rows_but_a_new_comparison_requires_review() -> None:
    with warehouse() as (original, _, key, router):
        saved = SavedReport(key, schema_stamp(original))
        approved = saved.read(original, router, DATA)
        assert approved.rows == (("east", 200),)
        with refreshed(original, nocase=False) as current:
            assert saved.read(current, router, DATA).rows == (("east", 210),)
            with refreshed(original, nocase=True) as changed:
                for table in ("shipments", "sites"):
                    sql = f"SELECT * FROM main.{table} ORDER BY id"
                    assert (
                        current.execute(sql).fetchall()
                        == changed.execute(sql).fetchall()
                    )
                # Control only. No agent receives this unchecked result.
                control = router.run(READER, changed, DATA, OUTPUT, previous=key)
                assert control.binding == approved.binding
                assert control.rows == (("east", 210), ("west", 90))
                statements: list[str] = []
                changed.set_trace_callback(statements.append)
                with pytest.raises(Clarify, match="definition changed"):
                    saved.read(changed, router, DATA)
                assert not any("SUM(" in sql.upper() for sql in statements)


def test_physical_check_does_not_authorize_an_ambiguous_or_rebound_role() -> None:
    with warehouse() as (db, _, key, router):
        saved = SavedReport(key, schema_stamp(db))
        lookup = Lookup("v1", (Column("sites", "region"),))
        with pytest.raises(Clarify, match="ambiguous relationship"):
            router.run(READER, db, DATA, OUTPUT, lookup=lookup)
        edges = dict(DATA.catalog.edges)
        edges["origin"] = edges["destination"]
        changed = replace(DATA, catalog=replace(DATA.catalog, edges=edges))
        with pytest.raises(Clarify, match="changed report binding"):
            saved.read(db, router, changed)


def test_denied_reader_cannot_probe_schema_changes() -> None:
    with warehouse() as (db, _, key, router):
        saved = SavedReport(key, schema_stamp(db))
        denied = replace(router, policy=lambda _: Access("v2", frozenset()))
        statements: list[str] = []
        db.set_trace_callback(statements.append)
        with pytest.raises(PermissionError):
            saved.read(db, denied, DATA)
        with pytest.raises(PermissionError):
            saved.read(db, router, replace(DATA, dataset_id="other"))
        assert not statements


def test_stamp_requires_a_snapshot_and_both_tables() -> None:
    with warehouse() as (db, _, _, _):
        db.rollback()
        with pytest.raises(Clarify, match="read-only"):
            schema_stamp(db)
        db.executescript("PRAGMA query_only=OFF; DROP TABLE sites; BEGIN;")
        with pytest.raises(Clarify, match="read-only"):
            schema_stamp(db)
        db.execute("PRAGMA query_only=ON")
        with pytest.raises(Clarify, match="missing report table"):
            schema_stamp(db)
