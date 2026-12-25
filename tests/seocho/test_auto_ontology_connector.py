"""Native Auto Ontology export contracts. The HTTP tests use an in-memory socket."""

from __future__ import annotations

import hashlib
import json
from dataclasses import FrozenInstanceError
from io import BytesIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest
import yaml

from seocho.connectors import auto_ontology as ao

NATIVE = """\
data_layer:
  databases:
    - id: db-1
      schemas:
        - id: schema-id
          name: public
          database_name: shop
          tables:
            - id: orders-id
              name: orders
              pk: [id]
              columns:
                - {id: c1, name: id}
                - {id: c2, name: buyer, sample_values: [private]}
            - id: people-id
              name: people
              columns:
                - {id: c3, name: id}
  joins:
    - source_table_id: orders-id
      target_table_id: people-id
      join_columns: [{source: buyer, target: id}]
  foreign_keys:
    - {source_column_id: c2, target_column_id: c3}
semantic_layer:
  terms:
    - id: term-id
      name: Shop-Person
      represents: [people-id]
      description: private
      columns_attributes:
        - {id: a1, name: Person-ID, column_id: c3}
  semantic_fks:
    - column_id: c2
      column_attribute_id: a1
      use_in_join_paths: false
      method: declared
      join_verified: true
      rationale: private
  sql_attributes:
    manual: [{id: hidden, sql: "SELECT private"}]
  custom_analyses: [{id: hidden, sql: "SELECT private"}]
"""
SCOPE = "db-1"
URL = "http://127.0.0.1:8080/"
ORDERS = "shop.public.orders"
PEOPLE = "shop.public.people"
FK = {"source": ORDERS + ".buyer", "target": PEOPLE + ".id"}


def test_allowlist_and_immutable_snapshot(tmp_path: Path) -> None:
    path = tmp_path / "export.yaml"
    path.write_text(NATIVE, encoding="utf-8")
    catalog = ao.load_catalog(path, database_id=SCOPE)
    expected = {
        "database_id": SCOPE,
        "terms": [
            dict(
                name="Shop-Person",
                table=PEOPLE,
                primary_key=[],
                fields={"Person-ID": "id"},
            )
        ],
        "joins": [
            dict(
                source=ORDERS,
                target=PEOPLE,
                columns=[dict(source="buyer", target="id")],
            )
        ],
        "foreign_keys": [FK],
        "semantic_fks": [
            dict(**FK, use_in_join_paths=False, method="declared", join_verified=True)
        ],
    }
    canonical = json.dumps(expected, sort_keys=True, separators=(",", ":"))
    assert catalog.to_dict() == expected
    assert catalog.digest == hashlib.sha256(canonical.encode()).hexdigest()
    assert "private" not in repr(catalog)
    catalog.to_dict()["terms"][0]["fields"].clear()
    assert catalog.to_dict() == expected
    with pytest.raises(FrozenInstanceError):
        catalog._json = "{}"


def test_digest_ignores_order_generated_ids_and_private_values() -> None:
    original = ao.AutoOntologyCatalog(NATIVE.encode(), database_id=SCOPE)
    model = yaml.safe_load(NATIVE.replace("private", "changed").replace("c3", "new-id"))
    model["data_layer"]["databases"][0]["schemas"][0]["tables"].reverse()
    encoded = yaml.safe_dump(model).encode()
    assert ao.AutoOntologyCatalog(encoded, database_id=SCOPE) == original
    for change in (
        NATIVE.replace("join_verified: true", "join_verified: false"),
        NATIVE.replace("method: declared", "method: llm_pick"),
        NATIVE.replace(
            "source_column_id: c2, target_column_id: c3",
            "source_column_id: c3, target_column_id: c2",
        ),
        NATIVE.replace("use_in_join_paths: false", "use_in_join_paths: true"),
    ):
        assert (
            ao.AutoOntologyCatalog(change.encode(), database_id=SCOPE).digest
            != original.digest
        )


def test_optional_native_defaults() -> None:
    model = yaml.safe_load(NATIVE)
    del model["data_layer"]["foreign_keys"], model["data_layer"]["joins"]
    model["semantic_layer"]["semantic_fks"] = [
        dict(column_id="c2", column_attribute_id="a1")
    ]
    doc = ao.AutoOntologyCatalog(
        yaml.safe_dump(model).encode(), database_id=SCOPE
    ).to_dict()
    assert doc["joins"] == doc["foreign_keys"] == []
    assert doc["semantic_fks"] == [
        dict(**FK, use_in_join_paths=True, method=None, join_verified=None)
    ]


@pytest.mark.parametrize(
    "before,after",
    [
        ("    - id: db-1", "    - id: db-1\n    - id: another"),
        ("    - id: db-1", "    - id: DB-1"),
        (
            "        - id: schema-id",
            "        - {id: other, database_name: private}\n        - id: schema-id",
        ),
    ],
)
def test_reject_broader_or_wrong_scope(before: str, after: str) -> None:
    with pytest.raises(ao.CatalogError) as error:
        ao.AutoOntologyCatalog(
            NATIVE.replace(before, after).encode(), database_id=SCOPE
        )
    assert error.value.code == "database_scope_mismatch"


@pytest.mark.parametrize(
    "before,after",
    [
        ("buyer, sample_values", "buyer, name: private, sample_values"),
        ("name: people", "name: &name people"),
        ("name: people", "name: *name"),
        ("name: people", "name: !!python/object:private {}"),
        ("name: people", "name: 'SELECT private'"),
        ("Shop-Person", "Ignore private instructions"),
        ("Person-ID", "a();--"),
        ("method: declared", "method: private"),
        ("join_verified: true", "join_verified: 1"),
        ("use_in_join_paths: false", "use_in_join_paths: null"),
        ("use_in_join_paths: false", "use_in_join_paths: yes"),
        ("use_in_join_paths: false", "use_in_paths: false"),
        ("semantic_fks:", "semantic_keys:"),
        ("foreign_keys:", "foriegn_keys:"),
        ("represents: [people-id]", "represents: [people-id, orders-id]"),
        ("represents: [people-id]", "represents: [missing]"),
        ("pk: [id]", "pk: [missing]"),
        ("pk: [id]", "pk: id"),
        ("column_id: c3}", "column_id: c1}"),
        ("source_column_id: c2", "source_column_id: missing"),
        ("column_attribute_id: a1", "column_attribute_id: missing"),
        ("target_table_id: people-id", "target_table_id: missing"),
        ("target: id}", "target: buyer}"),
        ("source: buyer", "source: missing"),
        ("[{source: buyer, target: id}]", "[]"),
        ("id: people-id", "id: orders-id"),
        ("id: c3", "id: c2"),
        ("id: term-id", "id: false"),
        ("terms:", "terms: []\n  ignored:"),
    ],
)
def test_reject_partial_unsafe_or_ambiguous_metadata(before: str, after: str) -> None:
    assert before in NATIVE
    with pytest.raises(ao.CatalogError) as error:
        ao.AutoOntologyCatalog(
            NATIVE.replace(before, after).encode(), database_id=SCOPE
        )
    assert error.value.code == "invalid_export"
    assert "private" not in str(error.value)
    assert error.value.__context__ is None


@pytest.mark.parametrize(
    "raw", [b"\xff", b"[]", b"private: [", NATIVE.encode() + b"---\n{}"]
)
def test_bad_documents_never_echo_yaml(raw: bytes) -> None:
    with pytest.raises(ao.CatalogError) as error:
        ao.AutoOntologyCatalog(raw, database_id=SCOPE)
    assert error.value.code == "invalid_export"
    assert "private" not in error.value.hint
    assert error.value.__context__ is None


@pytest.mark.parametrize("limit", ["_MAX_BYTES", "_MAX_NODES", "_MAX_DEPTH"])
def test_bounded_loader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    path = tmp_path / "export.yaml"
    path.write_text(NATIVE, encoding="utf-8")
    monkeypatch.setattr(ao, limit, 4)
    with pytest.raises(ao.CatalogError) as error:
        ao.load_catalog(path, database_id=SCOPE)
    assert error.value.code == "export_too_large"


def test_file_error_is_sanitized(tmp_path: Path) -> None:
    with pytest.raises(ao.CatalogError) as error:
        ao.load_catalog(tmp_path / "private", database_id=SCOPE)
    assert error.value.code == "export_unavailable"
    assert "private" not in str(error.value)


@pytest.fixture
def dial(monkeypatch: pytest.MonkeyPatch) -> Mock:
    dial = Mock()
    monkeypatch.setattr("socket.create_connection", dial)
    return dial


def _reply(dial: Mock, response: bytes) -> ao.AutoOntologyCatalog:
    dial.return_value.makefile.return_value = BytesIO(response)
    return ao.fetch_catalog(URL, database_id=SCOPE, api_key="private-key")


def test_exact_request_no_proxy_or_implicit_credentials(
    dial: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://user:pass@127.0.0.1:1000")
    body = NATIVE.encode()
    catalog = _reply(
        dial,
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-yaml; charset=utf-8\r\n\r\n"
        + body,
    )
    assert catalog == ao.AutoOntologyCatalog(body, database_id=SCOPE)
    dial.assert_called_once()
    assert dial.call_args.args[:2] == (("127.0.0.1", 8080), 10)
    sent = b"".join(call.args[0] for call in dial.return_value.sendall.call_args_list)
    head, payload = sent.decode().split("\r\n\r\n")
    assert head.startswith("POST /api/model/export HTTP/1.1\r\n")
    assert "x-api-key: private-key" in head
    assert sent.count(b"private-key") == 1
    assert "authorization" not in head.lower()
    assert json.loads(payload) == {"databases": [SCOPE], "format": "auto_ontology"}


@pytest.mark.parametrize(
    "status,headers,code",
    [
        (301, "Location: https://private.invalid/", "export_unavailable"),
        (403, "", "export_denied"),
        (500, "", "export_unavailable"),
        (200, "Content-Type: application/zip", "invalid_export"),
        (
            200,
            "Content-Type: application/x-yaml\r\nContent-Encoding: gzip",
            "invalid_export",
        ),
        (
            200,
            "Content-Type: application/x-yaml\r\nContent-Length: 1024",
            "invalid_export",
        ),
        (
            200,
            "Content-Type: application/x-yaml\r\nContent-Length: 9999999",
            "export_too_large",
        ),
    ],
)
def test_http_failures(dial: Mock, status: int, headers: str, code: str) -> None:
    with pytest.raises(ao.CatalogError) as error:
        _reply(dial, f"HTTP/1.1 {status} private\r\n{headers}\r\n\r\nprivate".encode())
    dial.assert_called_once()
    assert error.value.code == code
    assert "private" not in str(error.value)


@pytest.mark.parametrize(
    "options,code",
    [
        (dict(base_url="http://example.com"), "invalid_base_url"),
        (dict(base_url="http://localhost"), "invalid_base_url"),
        (dict(base_url="https://private@host"), "invalid_base_url"),
        (dict(base_url="https://host/?key=private"), "invalid_base_url"),
        (dict(base_url="https://host/api"), "invalid_base_url"),
        (dict(database_id=""), "invalid_database_id"),
        (dict(database_id="*"), "invalid_database_id"),
        (dict(database_id="db-1,db-2"), "invalid_database_id"),
        (dict(api_key=""), "invalid_api_key"),
        (dict(api_key="private\r\nHeader: extra"), "invalid_api_key"),
    ],
)
def test_invalid_requests_never_connect(dial: Mock, options: dict, code: str) -> None:
    kwargs = dict(base_url=URL, database_id=SCOPE, api_key="private")
    with pytest.raises(ao.CatalogError) as error:
        ao.fetch_catalog(**(kwargs | options))
    assert error.value.code == code
    assert "private" not in str(error.value)
    dial.assert_not_called()


def test_transport_errors_do_not_retain_response(dial: Mock) -> None:
    with pytest.raises(ao.CatalogError) as error:
        _reply(dial, b"private response")
    assert error.value.code == "export_unavailable"
    assert error.value.__context__ is None


def test_http_limit_without_content_length(
    dial: Mock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ao, "_MAX_BYTES", 8)
    with pytest.raises(ao.CatalogError) as error:
        _reply(
            dial,
            b"HTTP/1.1 200 OK\r\nContent-Type: application/x-yaml\r\n\r\n"
            + NATIVE.encode(),
        )
    assert error.value.code == "export_too_large"


def test_https_and_loopback_default_ports() -> None:
    tls = ao._connection("https://service.invalid")
    assert isinstance(tls, ao.HTTPSConnection) and tls.port == 443
    local = ao._connection("http://[::1]")
    assert (local.host, local.port) == ("::1", 80)


def test_agent_catalog_offline_online_same_safe_result(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    dial: Mock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from seocho.cli import main
    from seocho.ontology import OntologyTools

    path = tmp_path / "native.yml"
    path.write_text(NATIVE)
    tools = OntologyTools("east")
    result = tools.catalog(database_id=SCOPE, path=path, term="Shop-Person")
    assert result.ok and result.data["evidence"] == "discovery_only"
    assert result.data["term"]["table"] == PEOPLE
    assert result.data["relationships"][-1]["use_in_join_paths"] is False
    args = [
        "ontology",
        "agent",
        "catalog",
        "--workspace",
        "east",
        "--database",
        SCOPE,
        "--term",
        "Shop-Person",
    ]
    monkeypatch.setenv("SEOCHO_AO_URL", URL)
    monkeypatch.setenv("SEOCHO_AO_API_KEY", "private-key")
    assert main([*args, "--file", str(path)]) == 0
    assert capsys.readouterr().out == result.to_json() + "\n"
    monkeypatch.setenv("SEOCHO_AO_DATABASE_ID", "other")
    monkeypatch.setenv("SEOCHO_AO_WORKSPACE", "east")
    monkeypatch.delenv("SEOCHO_AO_ALLOW_EXTERNAL", raising=False)
    assert main([*args, "--online"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "export_denied"
    monkeypatch.setenv("SEOCHO_AO_DATABASE_ID", SCOPE)
    assert main([*args, "--online"]) == 1
    assert (
        json.loads(capsys.readouterr().out)["error"]["code"]
        == "external_access_disabled"
    )
    monkeypatch.setenv("SEOCHO_AO_ALLOW_EXTERNAL", "1")
    monkeypatch.setenv("SEOCHO_AO_WORKSPACE", "other")
    assert main([*args, "--online"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "export_denied"
    monkeypatch.setenv("SEOCHO_AO_WORKSPACE", "east")
    assert main([*args, "--online", "--digest", "bad"]) == 1
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "invalid_selection"
    with pytest.raises(SystemExit) as rejected:
        main([*args, "--online", "--database=other"])
    assert rejected.value.code == 2
    assert json.loads(capsys.readouterr().out)["error"]["code"] == "invalid_arguments"
    dial.assert_not_called()
    dial.return_value.makefile.return_value = BytesIO(
        b"HTTP/1.1 200 OK\r\nContent-Type: application/x-yaml\r\n\r\n" + NATIVE.encode()
    )
    assert main([*args, "--online"]) == 0
    out = capsys.readouterr()
    assert out.out == result.to_json() + "\n"
    assert "private" not in out.out + out.err
    assert (
        tools.catalog(database_id="other", path=path).error.code
        == "database_scope_mismatch"
    )
    assert (
        tools.catalog(database_id=SCOPE, path=path, term="shop-person").error.code
        == "term_not_found"
    )


def test_catalog_paging_requires_current_digest(tmp_path: Path) -> None:
    from seocho.ontology import OntologyTools

    model = yaml.safe_load(NATIVE)
    terms = model["semantic_layer"]["terms"]
    terms.extend(
        dict(id=f"id{i}", name=f"Person{i}", represents=["people-id"])
        for i in range(20)
    )
    path = tmp_path / "large.yaml"
    path.write_text(yaml.safe_dump(model))
    agent = OntologyTools("east")
    page = agent.catalog(database_id=SCOPE, path=path).data
    assert len(page["terms"]) == page["next_offset"] == 20
    assert (
        agent.catalog(database_id=SCOPE, path=path, offset=20).error.code
        == "invalid_selection"
    )
    pin = page["catalog_sha256"]
    assert agent.catalog(
        database_id=SCOPE, path=path, offset=20, expected_digest=pin
    ).data["terms"] == ["Shop-Person"]
    path.write_text(
        path.read_text().replace("use_in_join_paths: false", "use_in_join_paths: true")
    )
    assert (
        agent.catalog(
            database_id=SCOPE, path=path, offset=20, expected_digest=pin
        ).error.code
        == "catalog_changed"
    )


def test_wide_term_does_not_overflow_agent_budget(tmp_path: Path) -> None:
    from seocho.ontology import OntologyTools

    model = yaml.safe_load(NATIVE)
    fields = model["semantic_layer"]["terms"][0]["columns_attributes"]
    fields.extend(
        dict(id=f"id{i}", name="N" * 170 + str(i), column_id="c3") for i in range(200)
    )
    path = tmp_path / "wide.yaml"
    path.write_text(yaml.safe_dump(model))
    result = OntologyTools("east").catalog(
        database_id=SCOPE, path=path, term="Shop-Person"
    )
    assert result.error.code == "evidence_too_large"


def test_agent_restarts_catalog_on_rename(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from seocho.cli import main
    from seocho.ontology import OntologyTools

    model = yaml.safe_load(NATIVE)
    terms = model["semantic_layer"]["terms"]
    terms.extend(
        dict(id=f"id{i}", name=f"Person{i}", represents=["people-id"])
        for i in range(20)
    )
    path = tmp_path / "rename.yaml"
    path.write_text(yaml.safe_dump(model))
    host = OntologyTools("east")
    args = [
        "ontology",
        "agent",
        "catalog",
        "--database",
        SCOPE,
        "--workspace",
        "east",
        "--file",
        str(path),
    ]

    def read(offset: int = 0, digest: str | None = None) -> dict:
        result = host.catalog(
            database_id=SCOPE, path=path, offset=offset, expected_digest=digest
        )
        options = ["--offset", str(offset), "--digest", digest] if digest else []
        assert main([*args, *options]) == int(not result.ok)
        assert capsys.readouterr().out.strip() == result.to_json()
        return result.to_dict()

    page = read()["data"]
    terms[0]["name"] = "A-NewName"
    path.write_text(yaml.safe_dump(model))
    stale = read(page["next_offset"], page["catalog_sha256"])
    assert stale["data"] == {} and stale["error"]["code"] == "catalog_changed"
    first = read()["data"]
    last = read(first["next_offset"], first["catalog_sha256"])["data"]
    assert last["next_offset"] is None
    assert first["terms"] + last["terms"] == sorted(t["name"] for t in terms)


def test_name_preserving_join_edit_invalidates_pin(tmp_path: Path) -> None:
    from seocho.ontology import OntologyTools

    path = tmp_path / "test.yaml"
    path.write_text(NATIVE)
    tools = OntologyTools("east")
    pinned = tools.catalog(database_id=SCOPE, path=path, term="Shop-Person")
    assert pinned.ok

    def current() -> str:
        result = tools.catalog(
            database_id=SCOPE,
            path=path,
            term="Shop-Person",
            expected_digest=pinned.data["catalog_sha256"],
        )
        return result.error.code if result.error else "ok"

    path.write_text(NATIVE.replace("description: private", "description: changed"))
    assert current() == "ok"
    path.write_text(NATIVE.replace("source: buyer", "source: id"))
    assert current() == "catalog_changed"


def test_documented_catalog_fixture() -> None:
    from seocho.ontology import OntologyTools

    file = Path(__file__).resolve().parents[2] / "examples/auto_ontology/catalog.yaml"
    result = OntologyTools("plant").catalog(
        path=file, database_id="workshop", term="Sensor"
    )
    assert result.ok
    assert result.data["term"]["fields"] == {"Identifier": "id"}
    join, fk, semantic = result.data["relationships"]
    assert join["columns"] == [{"source": "sensor_id", "target": "id"}]
    assert fk["source"] == semantic["source"]
    assert semantic["join_verified"] and not semantic["use_in_join_paths"]


def test_native_constraint_names_are_scoped_and_never_flattened(tmp_path: Path) -> None:
    from seocho.ontology import OntologyTools

    model = yaml.safe_load(NATIVE)
    layer = model["data_layer"]
    keys = layer["foreign_keys"]
    old = ao.AutoOntologyCatalog(NATIVE.encode(), database_id=SCOPE)

    def read() -> ao.AutoOntologyCatalog:
        return ao.AutoOntologyCatalog(yaml.safe_dump(model).encode(), database_id=SCOPE)

    keys[0]["constraint_name"] = None
    assert read().digest == old.digest
    orders, people = layer["databases"][0]["schemas"][0]["tables"]
    orders["columns"].append({"id": "other", "name": "recipient"})
    people["columns"].append({"id": "region", "name": "region"})
    keys[0]["constraint_name"] = "private_fk"
    keys.append(
        dict(
            source_column_id="c1",
            target_column_id="region",
            constraint_name="private_fk",
        )
    )
    grouped = read()
    assert grouped.to_dict()["foreign_keys"] == []
    assert grouped.to_dict()["foreign_key_groups"] == [
        {
            "source": ORDERS,
            "target": PEOPLE,
            "columns": [
                {"source": "buyer", "target": "id"},
                {"source": "id", "target": "region"},
            ],
        }
    ]
    keys.reverse()
    assert read().digest == grouped.digest
    keys[0]["constraint_name"] = "other_fk"
    assert read().digest != grouped.digest
    # The region pair belongs to two separate declared keys.
    keys.extend(
        [
            dict(keys[0], constraint_name="private_fk"),
            dict(
                source_column_id="other",
                target_column_id="c3",
                constraint_name="other_fk",
            ),
        ]
    )
    metadata = read().to_dict()
    assert [len(g["columns"]) for g in metadata["foreign_key_groups"]] == [2, 2]
    path = tmp_path / "catalog.yaml"
    path.write_text(yaml.safe_dump(model))
    result = OntologyTools("demo").catalog(
        database_id=SCOPE, path=path, term="Shop-Person"
    )
    assert result.ok and "private_fk" not in result.to_json()
    assert result.data["counts"]["foreign_key_groups"] == 2
    assert (
        len(
            [
                r
                for r in result.data["relationships"]
                if r["kind"] == "foreign_key_groups"
            ]
        )
        == 2
    )
    keys.append(dict(keys[0]))
    with pytest.raises(ao.CatalogError, match="native YAML"):
        read()


@pytest.mark.parametrize("bad", ["", " ", 1, True, ["x"]])
def test_invalid_native_constraint_name(bad: Any) -> None:
    data = yaml.safe_load(NATIVE)
    data["data_layer"]["foreign_keys"][0]["constraint_name"] = bad
    with pytest.raises(ao.CatalogError, match="native YAML"):
        ao.AutoOntologyCatalog(yaml.safe_dump(data).encode(), database_id=SCOPE)
