"""Exercise the runtime proxy with its actual connector and a local driver double."""

from unittest.mock import MagicMock, Mock

import pytest

from seocho.query.query_proxy import QueryProxy, QueryRequest
from seocho.store.graph import WorkspaceFilterMissingError, WorkspaceScopeViolationError

from ..graph_connector import MultiGraphConnector


_SCOPED = "MATCH (n) WHERE n._workspace_id = $workspace_id RETURN n.name"


@pytest.mark.parametrize("cypher", [
    _SCOPED,
    "MATCH (n:Book {_workspace_id: $workspace_id}) RETURN count(n)",
    "MATCH (a)-[r:PRINTED]->(b) WHERE a._workspace_id = $workspace_id "
    "AND r._workspace_id = $workspace_id AND b._workspace_id = $workspace_id "
    "RETURN sum(r.pages)",
    "MATCH (a {_workspace_id:$workspace_id})-[r:PRINTED {_workspace_id:$workspace_id}]"
    "->(b {_workspace_id:$workspace_id}) RETURN b.name",
    "MATCH (a {_workspace_id:$workspace_id}) OPTIONAL MATCH (a)<-[r:PRINTED]-(b) "
    "WHERE (b.year = 2022 OR b.year = 2023) AND b._workspace_id = $workspace_id "
    "AND r._workspace_id = $workspace_id RETURN count(r)",
])
def test_proxy_binds_workspace_before_bolt(monkeypatch: pytest.MonkeyPatch, cypher: str) -> None:
    monkeypatch.setenv("SEOCHO_ENFORCE_WORKSPACE_FILTER", "1")
    connector = MultiGraphConnector()
    driver = MagicMock()
    monkeypatch.setattr(connector, "_get_driver", Mock(return_value=driver))
    session = driver.session.return_value.__enter__.return_value
    session.run.return_value = [Mock(data=Mock(return_value={"ok": 1}))]
    params = {"limit": 3}
    request = QueryRequest(cypher=cypher, workspace_id="alpha", params=params)
    assert QueryProxy(connector).query(request) == [{"ok": 1}]
    driver.session.assert_called_once_with(database="neo4j", default_access_mode="READ")
    session.run.assert_called_once_with(cypher, parameters={"limit": 3, "workspace_id": "alpha"})
    assert params == {"limit": 3}


@pytest.mark.parametrize(("workspace_id", "params"), [
    (None, {}), (None, {"workspace_id": "alpha"}), ("  ", {}),
    ("alpha", {"workspace_id": None}), ("alpha", {"workspace_id": ""}),
    ("alpha", {"workspace_id": "beta"}),
])
def test_runtime_needs_trusted_workspace_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, workspace_id: str | None, params: dict,
) -> None:
    connector = MultiGraphConnector()
    dispatch = Mock()
    monkeypatch.setattr(connector, "run_cypher", dispatch)
    with pytest.raises(WorkspaceScopeViolationError):
        connector.query(
            _SCOPED, workspace_id=workspace_id, params=params, enforce_workspace_filter=True,
        )
    dispatch.assert_not_called()


@pytest.mark.parametrize("cypher", [
    "MATCH (n) RETURN n",
    "MATCH (n) RETURN '$workspace_id'",
    "MATCH (n) WHERE n._workspace_id = $workspace_id_other RETURN n",
    "MATCH (n) WHERE n._workspace_id = $workspace_id DELETE n",
    "MATCH (n) WHERE n._workspace_id = $workspace_id OR true RETURN n",
    "MATCH (n) WHERE n._workspace_id = $workspace_id CALL db.labels() YIELD label RETURN label",
    "MATCH (a)-[r]->(b) WHERE a._workspace_id = $workspace_id "
    "AND b._workspace_id = $workspace_id RETURN count(*)",
    "MATCH (a)-[r]->(b) WHERE a._workspace_id = $workspace_id "
    "AND r._workspace_id = $workspace_id RETURN r",
    "MATCH (a)-[:PRINTED]->(b) WHERE a._workspace_id = $workspace_id "
    "AND b._workspace_id = $workspace_id RETURN b",
    "MATCH (a)-->(b) WHERE a._workspace_id = $workspace_id "
    "AND b._workspace_id = $workspace_id RETURN b",
    "MATCH (a) WHERE NOT a._workspace_id = $workspace_id RETURN a",
    "MATCH (a) WHERE a._workspace_id = $workspace_id OR a.public RETURN a",
    "MATCH (a) OPTIONAL MATCH (a) WHERE a._workspace_id = $workspace_id RETURN a",
    "MATCH (a) WHERE a._workspace_id = $workspace_id RETURN [(a)-->(b) | b]",
    "MATCH (a) WHERE a._workspace_id = $workspace_id RETURN count { MATCH (b) RETURN b }",
    "MATCH (a) WHERE a._workspace_id = $workspace_id WITH a MATCH (b) RETURN b",
    "MATCH (a)-[:NEXT*1..3 {_workspace_id:$workspace_id}]->(b) "
    "WHERE a._workspace_id = $workspace_id AND b._workspace_id = $workspace_id RETURN b",
])
def test_runtime_rejects_unscoped_reads_before_dispatch(
    monkeypatch: pytest.MonkeyPatch, cypher: str,
) -> None:
    connector = MultiGraphConnector()
    dispatch = Mock()
    monkeypatch.setattr(connector, "run_cypher", dispatch)
    with pytest.raises((WorkspaceFilterMissingError, WorkspaceScopeViolationError)):
        QueryProxy(connector, enforce_workspace_filter=True).query(
            QueryRequest(cypher=cypher, workspace_id="alpha"),
        )
    dispatch.assert_not_called()


def test_connector_forwards_explicit_target_and_preserves_legacy_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = MultiGraphConnector()
    dispatch = Mock(return_value="[]")
    monkeypatch.setattr(connector, "run_cypher", dispatch)
    connector.query("RETURN 1")
    dispatch.assert_called_once_with(query="RETURN 1", database="neo4j", params=None)
    connector.query(
        _SCOPED, workspace_id="alpha", params={"workspace_id": "alpha"},
        enforce_workspace_filter=True, graph_id="library",
    )
    dispatch.assert_called_with(
        query=_SCOPED, database=None, graph_id="library", params={"workspace_id": "alpha"},
        read_only=True,
    )


def test_proxy_forwards_graph_and_workspace_together(monkeypatch: pytest.MonkeyPatch) -> None:
    connector = MultiGraphConnector()
    dispatch = Mock(return_value="[]")
    monkeypatch.setattr(connector, "run_cypher", dispatch)
    QueryProxy(connector, enforce_workspace_filter=True).query(
        QueryRequest(cypher=_SCOPED, workspace_id="alpha", graph_id="library", database="catalog"),
    )
    dispatch.assert_called_once_with(
        query=_SCOPED, database="catalog", graph_id="library", params={"workspace_id": "alpha"},
        read_only=True,
    )
