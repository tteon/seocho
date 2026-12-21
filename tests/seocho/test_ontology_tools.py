"""Agent contract tests use synthetic files and optionally a live Rust worker."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import SH

from seocho import cli
from seocho.domains import compose_domain
from seocho.ontology import OntologyTools, RdfOntologyBundle, build_rdf_ontology_bundle
from seocho.ontology import agent_tools as agent_module

SENSOR = "http://www.w3.org/ns/sosa/Sensor"
NS = "https://seocho.dev/ontology/"
GOOD = f'<urn:private> a <{SENSOR}> ; <{NS}id> "private" .'


@pytest.fixture
def bundle(tmp_path: Path) -> RdfOntologyBundle:
    model = compose_domain("manufacturing", include=["sosa"]).ontology
    return build_rdf_ontology_bundle(model, tmp_path / "bundle")


@pytest.fixture
def data(tmp_path: Path) -> Path:
    path = tmp_path / "reading.ttl"
    path.write_text(GOOD)
    return path


@pytest.mark.parametrize(
    "body,code",
    [
        (GOOD, None),
        (
            GOOD.replace(SENSOR, "urn:sub")
            + f" <urn:sub> <http://www.w3.org/2000/01/rdf-schema#subClassOf> <{SENSOR}> .",
            None,
        ),
        (f"<urn:private> a <{SENSOR}> .", "constraint_violation"),
        ("", "no_targets"),
        ("<urn:private> a <urn:unrelated> .", "no_targets"),
        ("private broken data", "validation_failed"),
    ],
)
def test_validation_contract(
    bundle: RdfOntologyBundle,
    data: Path,
    body: str,
    code: str | None,
    capsys: pytest.CaptureFixture[str],
) -> None:
    data.write_text(body)
    sdk = OntologyTools("field")
    result = sdk.validate(bundle.directory, data, reuse=True)
    assert (result.error.code if result.error else None) == code
    if code == "constraint_violation":
        assert result.data["paths"] == [NS + "id"]
    if code == "no_targets":
        assert result.data["status"] == "vacuous"
    if code:
        assert sdk.validate(bundle.directory, data, reuse=True) == result
    else:
        assert result.data["typed_nodes"] == 1
    rc = cli.main(
        [
            "ontology",
            "agent",
            "validate",
            "--workspace",
            "field",
            "--bundle",
            str(bundle.directory),
            "--data",
            str(data),
        ]
    )
    out = capsys.readouterr()
    assert rc == int(code is not None)
    assert out.out == result.to_json() + "\n"
    assert "private" not in out.out + out.err


def test_reuse_binds_exact_graph_shapes_and_policy(
    bundle: RdfOntologyBundle, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = OntologyTools("east")

    def validate() -> agent_module.OntologyResult:
        return agent.validate(bundle.directory, data, reuse=True)

    assert agent.validate(bundle.directory, data).ok
    first = validate()
    assert first.ok and not first.data["reused"]
    first.data["typed_nodes"] = 345
    second = validate()
    assert second.data["reused"] and second.data["typed_nodes"] == 1
    assert (
        not OntologyTools("west")
        .validate(bundle.directory, data, reuse=True)
        .data["reused"]
    )
    assert (
        not OntologyTools("east")
        .validate(bundle.directory, data, reuse=True)
        .data["reused"]
    )
    assert not agent.validate(bundle.directory, data).data["reused"]
    data.write_text(GOOD + "\n")
    assert not validate().data["reused"]
    policy = {**second.data["policy"], "pyshacl": "next"}
    monkeypatch.setattr(agent_module, "validation_policy", lambda: policy)
    assert not validate().data["reused"]
    assert validate().data["reused"]
    bundle.shacl_path.write_text("tampered")
    assert validate().error.code == "invalid_bundle"


def test_incomplete_targets_fail_even_with_matching_local_node(
    bundle: RdfOntologyBundle, data: Path
) -> None:
    g = Graph().parse(bundle.shacl_path)
    g.remove((None, SH.targetClass, URIRef(SENSOR)))
    g.serialize(bundle.shacl_path, format="turtle")
    manifest = json.loads(bundle.manifest_path.read_text())
    files = manifest["files"]
    files["shapes.ttl"] = hashlib.sha256(bundle.shacl_path.read_bytes()).hexdigest()
    manifest["bundle_sha256"] = hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    bundle.manifest_path.write_text(json.dumps(manifest))
    data.write_text(GOOD + f' <urn:local> a <{NS}Sensor> ; <{NS}id> "ok" .')
    agent = OntologyTools("west")
    assert agent.describe(bundle.directory).error.code == "invalid_shapes"
    assert agent.validate(bundle.directory, data).error.code == "validation_failed"


def test_registry_pin_and_unhashed_annotations(
    bundle: RdfOntologyBundle, capsys: pytest.CaptureFixture[str]
) -> None:
    manifest = json.loads(bundle.manifest_path.read_text())
    manifest["ontology"]["package_id"] = "untrusted"
    bundle.manifest_path.write_text(json.dumps(manifest))
    agent = OntologyTools("east", expected_bundle_sha256=bundle.digest)
    identity = agent.describe(bundle.directory).data
    assert identity["package_id"] == "manufacturing" and SENSOR in identity["targets"]
    changed = OntologyTools("east", expected_bundle_sha256="a" * 64).describe(
        bundle.directory
    )
    assert changed.error.code == "bundle_changed"
    assert (
        cli.main(
            [
                "ontology",
                "agent",
                "describe",
                "--workspace",
                "east",
                "--bundle",
                str(bundle.directory),
                "--bundle-sha256",
                "a" * 64,
            ]
        )
        == 1
    )
    assert capsys.readouterr().out.strip() == changed.to_json()


@pytest.mark.parametrize(
    "args",
    [
        ["unknown", "private"],
        [
            "describe",
            "--bundle",
            "dir",
            "--workspace",
            "west",
            "--workspace=private",
            "--workspace",
            "other",
        ],
        ["describe", "--workspace", "private"],
        ["lookup", "--api-key", "private"],
        ["describe", "--offset", "private", "--online"],
    ],
)
def test_bad_arguments_are_json_and_do_not_echo_input(
    args: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["ontology", "agent", *args])
    assert exc.value.code == 2
    out = capsys.readouterr()
    assert "private" not in out.out + out.err
    assert json.loads(out.out)["error"]["code"] == "invalid_arguments"


def test_configure_and_lookup_failures(
    bundle: RdfOntologyBundle, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    conf = tmp_path / "ox.json"
    sock = tmp_path / "x"
    host = OntologyTools("east")
    assert host.configure(bundle.directory, socket=sock, output=conf).ok
    obj = json.loads(conf.read_text())
    assert obj["workspace_id"] == "east" and obj["bundle_sha256"] == bundle.digest
    assert (
        host.configure(bundle.directory, socket=sock, output=conf).error.code
        == "config_unavailable"
    )
    assert host.lookup(bundle.directory, "Sensor", socket=sock).error.retryable
    client = agent_module.OxigraphReadModelClient
    monkeypatch.setattr(
        client, "_request", lambda *a: {"ok": True, "found": True, "uri": "urn:fake"}
    )
    assert (
        host.lookup(bundle.directory, "Sensor", socket=sock).error.code
        == "scope_mismatch"
    )

    def ambiguous(*args: object) -> None:
        raise RuntimeError("Oxigraph read model error: ambiguous_term")

    monkeypatch.setattr(client, "_request", ambiguous)
    assert (
        host.lookup(bundle.directory, "Sensor", socket=sock).error.code
        == "ambiguous_term"
    )


def test_scoped_rust_worker(
    bundle: RdfOntologyBundle, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = os.getenv("SEOCHO_TEST_OXIGRAPH")
    if not worker:
        pytest.skip("Set SEOCHO_TEST_OXIGRAPH to the compiled worker")
    host = OntologyTools("east")
    with tempfile.TemporaryDirectory(dir="/tmp") as temp:
        sock = Path(temp) / "read.sock"
        config = Path(temp) / "config.json"
        assert host.configure(bundle.directory, socket=sock, output=config).ok
        process = subprocess.Popen([worker, str(config)])
        try:
            deadline = time.monotonic() + 5
            while not sock.exists() and time.monotonic() < deadline:
                assert process.poll() is None
                time.sleep(0.01)
            found = host.lookup(bundle.directory, "Sensor", socket=sock)
            assert found.ok and found.data["uri"] == SENSOR
            assert (
                cli.main(
                    [
                        "ontology",
                        "agent",
                        "lookup",
                        "--workspace",
                        "east",
                        "--bundle",
                        str(bundle.directory),
                        "--socket",
                        str(sock),
                        "--term",
                        "Sensor",
                    ]
                )
                == 0
            )
            assert capsys.readouterr().out.strip() == found.to_json()
            assert (
                host.lookup(bundle.directory, "Unknown", socket=sock).error.code
                == "term_not_found"
            )
            assert (
                OntologyTools("west")
                .lookup(bundle.directory, "Sensor", socket=sock)
                .error.code
                == "scope_mismatch"
            )
        finally:
            process.terminate()
            process.wait(timeout=5)


def test_mixed_subjects_never_pass_or_reuse(
    bundle: RdfOntologyBundle, data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    agent = OntologyTools("west")
    assert agent.validate(bundle.directory, data, reuse=True).ok
    data.write_text(
        GOOD + ' <urn:private> <urn:connected> _:b . _:b <urn:unit> "private" .'
    )
    for _ in range(2):
        result = agent.validate(bundle.directory, data, reuse=True)
        assert result.error.code == "untargeted_subjects"
        assert result.data["untargeted_subjects"] == 1
        assert not result.data["reused"]
    assert (
        cli.main(
            [
                "ontology",
                "agent",
                "validate",
                "--workspace",
                "west",
                "--bundle",
                str(bundle.directory),
                "--data",
                str(data),
            ]
        )
        == 1
    )
    assert capsys.readouterr().out.strip() == result.to_json()


def test_relative_iris_are_independent_of_location(
    bundle: RdfOntologyBundle, data: Path, tmp_path: Path
) -> None:
    agent = OntologyTools("west")
    copy = tmp_path / "elsewhere" / "reading.ttl"
    copy.parent.mkdir()
    content = (
        GOOD.replace("urn:private", "reading").replace(f"<{NS}id>", "<id>").encode()
    )
    data.write_bytes(content)
    copy.write_bytes(content)
    for path in (data, copy):
        assert (
            agent.validate(bundle.directory, path, reuse=True).error.code
            == "constraint_violation"
        )
    content = f"@base <{NS}> .\n".encode() + content
    data.write_bytes(content)
    copy.write_bytes(content)
    first = agent.validate(bundle.directory, data, reuse=True)
    assert first.ok and first.data["data_sha256"] == hashlib.sha256(content).hexdigest()
    assert agent.validate(bundle.directory, copy, reuse=True).data["reused"]
    assert agent.validate(bundle.directory, copy) == first
