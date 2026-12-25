"""Host contract tests for the optional AO tool. No network or MCP install."""

import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from seocho.memory.agent import Scope
from seocho.semantic_layer.reviewed_import import PathError
from seocho.semantic_layer.ossie_import import Reference
from seocho.semantic_layer.role_sql import Clarify


class ToolError(Exception):
    pass


@pytest.fixture
def tool(monkeypatch):
    root = Path(__file__).resolve().parents[2] / "examples/auto_ontology"
    monkeypatch.syspath_prepend(str(root))
    from seocho_ao_memory.reports import Snapshot, register

    token = SimpleNamespace(subject="reader", client_id="reports", scopes=["openid"])
    monkeypatch.setitem(
        sys.modules,
        "fastmcp.server.dependencies",
        SimpleNamespace(get_access_token=lambda: token),
    )
    monkeypatch.setitem(
        sys.modules, "fastmcp.exceptions", SimpleNamespace(ToolError=ToolError)
    )
    record = MagicMock()
    record.run.return_value = SimpleNamespace(
        output=(("country", "TEXT"), ("revenue", "INTEGER")),
        rows=(("US", 120),),
        effective_plan=SimpleNamespace(unit="USD"),
    )
    snapshot = Snapshot(
        scope=Scope("demo", "reader", "agent", "s"),
        router=MagicMock(),
        report=record,
        db=MagicMock(),
        data=MagicMock(),
        source={},
        converted={},
        exported={},
    )
    open_report = MagicMock(return_value=nullcontext(snapshot))
    server = MagicMock()
    register(server, open_report, client_id="reports")
    assert server.tool.call_args.kwargs["annotations"]["readOnlyHint"]
    return server.tool.return_value.call_args.args[0], token, open_report, record


def test_only_id_and_current_result(tool):
    call, _, registry, record = tool
    assert call("sales-1") == dict(
        status="ok", columns=["country", "revenue"], rows=[["US", 120]], unit="USD"
    )
    caller, key = registry.call_args.args
    assert (caller.subject, caller.client_id, caller.scopes, key) == (
        "reader",
        "reports",
        ("openid",),
        "sales-1",
    )
    record.run.assert_called_once()
    with pytest.raises(TypeError):
        call("sales-1", sql="SELECT 1")


@pytest.mark.parametrize(
    "field,bad",
    [
        ("subject", None),
        ("client_id", "unknown"),
        ("client_id", "other"),
        ("scopes", []),
    ],
)
def test_identity_before_lookup(tool, field, bad):
    call, token, registry, record = tool
    setattr(token, field, bad)
    with pytest.raises(ToolError, match="unavailable"):
        call("sales")
    registry.assert_not_called()
    record.run.assert_not_called()


def test_subject_and_id_validation(tool):
    call, token, registry, record = tool
    for value in ("", "a/b", "a" * 81, None, "SELECT 1"):
        with pytest.raises(ToolError, match="unavailable"):
            call(value)
    registry.assert_not_called()
    token.subject = "another"
    with pytest.raises(ToolError, match="unavailable"):
        call("sales")
    record.run.assert_not_called()


def test_blocked_report_returns_no_host_details(tool):
    call, _, registry, record = tool
    record.run.side_effect = PathError(
        "E_NO_PATH", Reference("private", "orders", "customers", "id")
    )
    with pytest.raises(ToolError, match="E_NO_PATH"):
        call("sales")
    record.run.side_effect = Clarify("private")
    with pytest.raises(ToolError, match=r"^Report needs review\.$"):
        call("sales")
    registry.side_effect = ValueError("private")
    with pytest.raises(ToolError, match=r"^Report unavailable\.$"):
        call("sales")


def test_pickup_definition_needs_an_independent_host_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Synthetic GraphQL input, no running DataHub or PostgreSQL required."""
    from seocho.connectors.datahub import DEFAULT_APPROVED_TAG
    from seocho.connectors.auto_ontology import AutoOntologyCatalog

    root = Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(root / "examples/auto_ontology"))
    from reviewed_pickup import TERM, bind_pickup, candidate

    entity = {
        "urn": TERM,
        "properties": {"name": "Pickup", "description": "Collection hub."},
        "tags": {"tags": [{"tag": {"name": DEFAULT_APPROVED_TAG}}]},
    }
    original = candidate("demo", "logistics", entity)
    assert original.terms.path == ("pickup",)
    assert original.revision != candidate("other", "logistics", entity).revision
    for change in ({"tags": {}}, {"urn": "other"}, {"properties": {"name": "Pickup"}}):
        with pytest.raises(Clarify):
            candidate("demo", "logistics", {**entity, **change})
    entity["properties"] = {"name": "Pickup", "description": "Destination hub."}
    current = candidate("demo", "logistics", entity)
    raw = (root / "tests/seocho/fixtures/semantic/deliveries.yaml").read_bytes()
    with pytest.raises(Clarify, match="needs review"):
        bind_pickup(
            None,
            "demo",
            AutoOntologyCatalog(raw, database_id="logistics"),
            database_id="logistics",
            current=current,
            reviewed_revision=original.revision,
        )
