"""Check a receiver's shipment links before reusing an approved origin report."""

import argparse
import csv
import sqlite3
import subprocess
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory

from seocho.cli.demo import DATA, DDL, OUTPUT, READER, warehouse
from seocho.semantic_layer.role_sql import Clarify
from seocho.semantic_layer.sql_router import Budget, Confirmed, Report, Router
from seocho.semantic_layer.verified_sql import Change, Plan

HERE = Path(__file__).resolve().parent
REQUEST = Plan(
    "v1", ("region",), (("year", 2025), ("segment", "small")), "items", "items"
)
Links = list[tuple[str, str]]


class RoleMismatch(Clarify):
    """The receiver cannot substantiate this role for the selected shipments."""


def replay(
    db: sqlite3.Connection, router: Router, key: str, read_links: Callable[[], Links]
) -> Report:
    """Run inside the authorized host. Only the reviewed report leaves it."""
    filters = ("year", "segment")
    preview = router.preview(
        READER,
        db,
        DATA,
        OUTPUT,
        previous=key,
        changes=(Change("year", 2024, 2025),),
        required_filters=filters,
    )
    if (
        preview.plan != REQUEST
        or preview.field_roles != (("origin",),)
        or preview.filter_roles != ((), ("origin",))
    ):
        raise Clarify("expected origin for both region and segment")

    # Use the independent dispatch register, before a segment filter can hide a swap.
    expected = list(
        db.execute(
            "SELECT 'http://example.org/shipment/' || id, 'http://example.org/site/' || origin "
            "FROM shipments WHERE year = ?",
            (2025,),
        )
    )
    if not expected or any(site is None for _, site in expected):
        raise RoleMismatch("incomplete dispatch register")
    if Counter(read_links()) != Counter(expected):
        raise RoleMismatch("review the shipment-to-origin mapping")

    return router.run(
        READER,
        db,
        DATA,
        OUTPUT,
        confirmed=Confirmed(preview, REQUEST),
        required_filters=filters,
        budget=Budget(memory_reads=3),
    )


def ontop_links(ontop: Path, view: str) -> Links:
    """Run a fixed R2RML mapping and query on a disposable DuckDB copy."""
    import duckdb

    with TemporaryDirectory() as folder:
        database = Path(folder) / "receiver.duckdb"
        with duckdb.connect(str(database)) as db:
            db.execute(DDL)
            db.execute(view)
        properties = Path(folder) / "receiver.properties"
        properties.write_text(
            f"jdbc.driver=org.duckdb.DuckDBDriver\njdbc.url=jdbc:duckdb:{database}\n"
            "jdbc.user=\njdbc.password=\n",
            encoding="utf-8",
        )
        # Some CLI versions can return success without producing a result.
        output = Path(folder) / "links.csv"
        subprocess.run(
            [
                str(ontop.resolve(strict=True)),
                "query",
                "-p",
                str(properties),
                "-m",
                str(HERE / "origin.ttl"),
                "-q",
                str(HERE / "origin.rq"),
                "-o",
                str(output),
            ],
            check=True,
            timeout=60,
            capture_output=True,
        )
        with output.open(newline="", encoding="utf-8") as f:
            rows = csv.reader(f, strict=True)
            if next(rows, None) != ["shipment", "site"]:
                raise Clarify("unexpected SPARQL projection")
            return [(shipment, site) for shipment, site in rows]


def receiver(swapped: bool, ontop: Path | None) -> Links:
    # Only the view changes. The predicate, column names and data stay fixed.
    column = "destination" if swapped else "origin"
    view = (
        f"CREATE VIEW dispatch_2025 AS SELECT id, {column} AS site_id "
        "FROM shipments WHERE year=2025"
    )
    if ontop is not None:
        return ontop_links(ontop, view)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(DDL)
        db.execute(view)
        return list(
            db.execute(
                "SELECT 'http://example.org/shipment/' || d.id, 'http://example.org/site/' || s.id "
                "FROM dispatch_2025 d JOIN sites s ON d.site_id = s.id"
            )
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ontop",
        type=Path,
        help="Path to a trusted Ontop CLI with the DuckDB JDBC driver",
    )
    args = parser.parse_args()
    print("Ontop / DuckDB" if args.ontop else "SQLite fixture (no RDF engine)")
    with warehouse() as (db, _, key, router):
        for label, swapped in (
            ("Original", False),
            ("Swapped", True),
            ("Restored", False),
        ):
            try:
                report = replay(db, router, key, partial(receiver, swapped, args.ontop))
            except RoleMismatch as exc:
                if not swapped:
                    raise
                print(label, "HELD", exc)
            else:
                if swapped:
                    raise RuntimeError("the changed mapping escaped review")
                print(label, report.route, report.rows)


if __name__ == "__main__":
    main()
