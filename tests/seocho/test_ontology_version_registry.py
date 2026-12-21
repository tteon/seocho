"""Set SEOCHO_TEST_REGISTRY_POSTGRES=1 to exercise a disposable local postgres:16."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest

from seocho.ontology import (
    NodeDef,
    Ontology,
    OntologyTools,
    P,
    RdfOntologyBundle,
    build_rdf_ontology_bundle,
)
from seocho.ontology.version_registry import OntologyVersionRegistry


def _bundle(root: Path, *, required: bool) -> RdfOntologyBundle:
    ontology = Ontology(
        "plant",
        package_id="sensor",
        version="1.0.0",
        nodes={"Sensor": NodeDef(properties={"id": P(str, required=required)})},
    )
    return build_rdf_ontology_bundle(ontology, root)


def test_rejects_unscoped_or_tampered_bundles_before_sql(tmp_path: Path) -> None:
    for workspace in ("", "  ", "east "):
        with pytest.raises(ValueError, match="workspace"):
            OntologyVersionRegistry(None, workspace_id=workspace)
    bundle = _bundle(tmp_path, required=True)
    bundle.shacl_path.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="digest mismatch"):
        OntologyVersionRegistry(None, workspace_id="east").register(tmp_path)


@pytest.fixture(scope="module")
def connect() -> Iterator[Callable[[], Any]]:
    if os.getenv("SEOCHO_TEST_REGISTRY_POSTGRES") != "1":
        pytest.skip(
            "Requires explicit opt-in to start a disposable PostgreSQL container"
        )
    import psycopg

    password = secrets.token_hex(24)
    container = subprocess.check_output(
        [
            "docker",
            "run",
            "--rm",
            "--pull=never",
            "-d",
            "-e",
            "POSTGRES_PASSWORD",
            "--tmpfs",
            "/var/lib/postgresql/data",
            "-p",
            "127.0.0.1::5432",
            "postgres:16",
        ],
        text=True,
        env={**os.environ, "POSTGRES_PASSWORD": password},
    ).strip()
    try:
        endpoint = subprocess.check_output(
            ["docker", "port", container, "5432/tcp"], text=True
        )
        host, port = endpoint.strip().split(":")
        assert host == "127.0.0.1"

        def open_db() -> Any:
            return psycopg.connect(
                host=host,
                hostaddr=host,
                port=port,
                user="postgres",
                password=password,
                dbname="postgres",
                connect_timeout=2,
            )

        deadline = time.monotonic() + 30
        while True:
            try:
                with open_db() as db:
                    OntologyVersionRegistry(db, workspace_id="setup").install()
                break
            except psycopg.OperationalError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)
        yield open_db
    finally:
        subprocess.run(["docker", "rm", "-f", container], check=True)


@pytest.mark.integration
def test_workspace_pins_verified_source_metadata_only(
    connect: Callable[[], Any], tmp_path: Path
) -> None:
    first = _bundle(tmp_path / "first", required=True)
    other = _bundle(tmp_path / "other", required=False)
    assert first.turtle_path.read_bytes() == other.turtle_path.read_bytes()
    manifest = json.loads(first.manifest_path.read_text())
    manifest["ontology"].update(package_id="forged", version="2.0.0")
    first.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    expected = dict(
        package_id="sensor",
        version="1.0.0",
        bundle_sha256=first.digest,
        turtle_sha256=hashlib.sha256(first.turtle_path.read_bytes()).hexdigest(),
    )
    with connect() as db:
        east = OntologyVersionRegistry(db, workspace_id="east")
        west = OntologyVersionRegistry(db, workspace_id="west")
        east.install()
        assert east.register(first.directory) == expected
        assert east.register(str(first.directory)) == expected
        with pytest.raises(ValueError, match="different bundle"):
            east.register(other.directory)
        pin = east.resolve("sensor", "1.0.0")
        assert pin == expected
        agent = OntologyTools("east", expected_bundle_sha256=pin["bundle_sha256"])
        assert agent.describe(first.directory).ok
        assert agent.describe(other.directory).error.code == "bundle_changed"
        assert east.resolve("forged", "2.0.0") is None
        assert west.resolve("sensor", "1.0.0") is None
        with db.transaction(force_rollback=True):
            workspace_pin = {**expected, "bundle_sha256": other.digest}
            assert west.register(other.directory) == workspace_pin
            assert west.resolve("sensor", "1.0.0") == workspace_pin
        assert west.resolve("sensor", "1.0.0") is None
        rows = db.execute(
            "SELECT * FROM seocho.ontology_versions WHERE workspace_id='east'"
        )
        assert {column.name for column in rows.description} == {
            "workspace_id",
            *expected,
        }
        assert len(rows.fetchall()) == 1


@pytest.mark.integration
def test_concurrent_pins_agree_or_refuse(
    connect: Callable[[], Any], tmp_path: Path
) -> None:
    a = _bundle(tmp_path / "a", required=True)
    b = _bundle(tmp_path / "b", required=False)
    barrier = Barrier(4, timeout=10)

    def register(bundle: RdfOntologyBundle) -> str | None:
        with connect() as db:
            registry = OntologyVersionRegistry(db, workspace_id="race")
            barrier.wait()
            try:
                return registry.register(bundle.directory)["bundle_sha256"]
            except ValueError as exc:
                assert "different bundle" in str(exc)
                return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(register, [a, b, a, b]))
    with connect() as db:
        pin = OntologyVersionRegistry(db, workspace_id="race").resolve(
            "sensor", "1.0.0"
        )
    assert pin is not None
    winner = pin["bundle_sha256"]
    assert winner in (a.digest, b.digest)
    assert results == [
        item.digest if item.digest == winner else None for item in (a, b, a, b)
    ]
