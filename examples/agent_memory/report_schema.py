"""Keep the warehouse report's SQLite comparison rules across handoffs."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass

from seocho.cli.demo import DATA, OUTPUT, READER, warehouse
from seocho.memory.agent.types import digest
from seocho.semantic_layer.role_sql import Clarify
from seocho.semantic_layer.sql_handoff import REVIEW
from seocho.semantic_layer.sql_router import Report, Router
from seocho.semantic_layer.verified_sql import Dataset


class DefinitionChanged(Clarify):
    """An approved table definition has changed."""


def schema_stamp(db: sqlite3.Connection) -> str:
    """The host knows the two main tables of this fixed origin report."""
    if not db.in_transaction or not db.execute("PRAGMA query_only").fetchone()[0]:
        raise Clarify("use a read-only snapshot")
    tables = db.execute(
        "SELECT name, sql FROM main.sqlite_master WHERE type = 'table' "
        "AND name IN ('shipments', 'sites') ORDER BY name"
    ).fetchall()
    if len(tables) != 2 or any(not ddl for _, ddl in tables):
        raise Clarify("missing report table")
    return digest("warehouse-schema-v1", tables)


@dataclass(frozen=True, repr=False)
class SavedReport:
    # Keep this pair in the host's private store, outside agent messages.
    key: str
    stamp: str

    def read(self, db: sqlite3.Connection, router: Router, data: Dataset) -> Report:
        # Only the authorized demo reader can inspect this warehouse.
        if (data.workspace_id, data.dataset_id) != (DATA.workspace_id, DATA.dataset_id):
            raise PermissionError("unknown warehouse")
        router.policy(READER).require(
            data.dataset_id, REVIEW, "calendar", "directory", "dispatch"
        )
        if schema_stamp(db) != self.stamp:
            raise DefinitionChanged(
                "report table definition changed, request a new review"
            )
        # The router still checks the caller, receipt and current role bindings.
        return router.run(READER, db, data, OUTPUT, previous=self.key)


@contextmanager
def refreshed(
    source: sqlite3.Connection, *, nocase: bool
) -> Iterator[sqlite3.Connection]:
    """Build a disposable later snapshot. Both variants have the same rows."""
    with closing(sqlite3.connect(":memory:")) as db:
        source.backup(db)
        db.executescript("""
            UPDATE sites SET segment = 'SMALL' WHERE id = 2;
            UPDATE shipments SET pieces = 110 WHERE id = 1;
            CREATE TABLE unrelated(id INTEGER);
        """)
        if nocase:
            sites = db.execute("SELECT id, region, segment FROM sites").fetchall()
            db.execute("DROP TABLE sites")
            db.execute(
                "CREATE TABLE sites(id INTEGER PRIMARY KEY, region TEXT, "
                "segment TEXT COLLATE NOCASE)"
            )
            db.executemany("INSERT INTO sites VALUES (?, ?, ?)", sites)
        db.executescript("PRAGMA query_only=ON; BEGIN;")
        yield db


def main() -> None:
    with warehouse() as (original, _, key, router):
        saved = SavedReport(key, schema_stamp(original))
        print("Approved:", saved.read(original, router, DATA).rows)
        with refreshed(original, nocase=False) as db:
            print("Updated rows:", saved.read(db, router, DATA).rows)
        with refreshed(original, nocase=True) as db:
            try:
                saved.read(db, router, DATA)
            except DefinitionChanged as exc:
                print("Withheld:", exc)
            else:
                raise AssertionError("changed comparison reached the reader")


if __name__ == "__main__":
    main()
