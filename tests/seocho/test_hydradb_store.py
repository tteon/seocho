"""Offline unit tests for HydraDBGraphStore.

These tests inject a fake Bolt driver. They do not open a network connection
and they do not talk to a live HydraDB server.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.store.graph import EnsureConstraintsError, WorkspaceFilterMissingError
from seocho.store.hydradb import HydraDBGraphStore, hydradb_vertex_id


class _FakeResult:
    def __init__(
        self,
        records: Optional[List[Dict[str, Any]]] = None,
        counters: Optional[SimpleNamespace] = None,
    ) -> None:
        self._records = list(records or [])
        self._counters = counters or SimpleNamespace(
            nodes_created=0,
            relationships_created=0,
            nodes_deleted=0,
            relationships_deleted=0,
            properties_set=0,
        )

    def __iter__(self):
        return iter(self._records)

    def consume(self) -> SimpleNamespace:
        return SimpleNamespace(counters=self._counters)

    def single(self) -> Optional[Dict[str, Any]]:
        return self._records[0] if self._records else None


class _FakeSession:
    def __init__(self, driver: "_FakeDriver") -> None:
        self._driver = driver

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *exc: Any) -> None:
        return None

    def run(self, query: str, parameters: Any = None, **kwargs: Any) -> _FakeResult:
        params: Dict[str, Any] = {}
        if isinstance(parameters, dict):
            params.update(parameters)
        elif parameters is not None:
            params["parameters"] = parameters
        params.update(kwargs)
        self._driver.calls.append((query, params))
        return self._driver.handle(query, params)


class _FakeDriver:
    def __init__(self) -> None:
        self.calls: List[tuple[str, Dict[str, Any]]] = []
        self.close_calls = 0
        self.schema_labels = [["Company"], ["Person"]]
        self.schema_rel_types = ["WORKS_AT"]
        self.schema_keys = [["name", "id", "_workspace_id"]]
        self.node_count = 2
        self.rel_count = 1
        self.fail_schema = False

    def session(self, database: Any = None, **kwargs: Any) -> _FakeSession:
        self.last_database = database
        return _FakeSession(self)

    def close(self) -> None:
        self.close_calls += 1

    def handle(self, query: str, params: Dict[str, Any]) -> _FakeResult:
        upper = query.upper()
        if "CREATE CONSTRAINT" in upper or "CREATE INDEX" in upper:
            raise AssertionError(f"HydraDB store sent unsupported DDL: {query}")
        if "CALL DB." in upper:
            raise AssertionError(f"HydraDB store sent unsupported procedure: {query}")

        if "RETURN COUNT(*)" in upper or "RETURN COUNT(*) AS CNT" in upper:
            if "-[R]->" in upper.replace(" ", "") or "-[r]->" in query:
                return _FakeResult([{"cnt": self.rel_count}])
            return _FakeResult([{"cnt": self.node_count}])

        if "LABELS(N)" in upper:
            if self.fail_schema:
                raise RuntimeError("schema probe unsupported")
            return _FakeResult([{"labels": labels} for labels in self.schema_labels])
        if "TYPE(R)" in upper:
            if self.fail_schema:
                raise RuntimeError("schema probe unsupported")
            return _FakeResult(
                [{"relationship_type": rel} for rel in self.schema_rel_types]
            )
        if "KEYS(N)" in upper:
            if self.fail_schema:
                raise RuntimeError("schema probe unsupported")
            return _FakeResult([{"keys": keys} for keys in self.schema_keys])

        if "RETURN" in upper and "UNWIND" not in upper and "DELETE" not in upper:
            return _FakeResult([{"ok": True, "workspace_id": params.get("workspace_id")}])

        rows = params.get("rows") or []
        if "MERGE (N {ID: ROW.VERTEX_ID})" in upper:
            return _FakeResult(
                counters=SimpleNamespace(
                    nodes_created=len(rows),
                    relationships_created=0,
                    nodes_deleted=0,
                    relationships_deleted=0,
                    properties_set=0,
                )
            )
        if "MERGE (S)-[R:" in upper:
            return _FakeResult(
                counters=SimpleNamespace(
                    nodes_created=0,
                    relationships_created=len(rows),
                    nodes_deleted=0,
                    relationships_deleted=0,
                    properties_set=0,
                )
            )
        return _FakeResult(
            counters=SimpleNamespace(
                nodes_created=0,
                relationships_created=0,
                nodes_deleted=self.node_count,
                relationships_deleted=self.rel_count,
                properties_set=1,
            )
        )


def _store(driver: Optional[_FakeDriver] = None, **kwargs: Any) -> HydraDBGraphStore:
    return HydraDBGraphStore(driver=driver or _FakeDriver(), **kwargs)


def _ontology() -> Ontology:
    return Ontology(
        name="company_graph",
        nodes={
            "Company": NodeDef(properties={"name": P(str, unique=True)}),
            "Person": NodeDef(properties={"name": P(str, unique=True)}),
        },
        relationships={
            "WORKS_AT": RelDef(source="Person", target="Company"),
        },
    )


def test_hydradb_vertex_id_is_deterministic_non_negative_60_bit():
    first = hydradb_vertex_id("acme", "Acme Corp")
    second = hydradb_vertex_id("acme", "Acme Corp")
    other_ws = hydradb_vertex_id("other", "Acme Corp")
    other_id = hydradb_vertex_id("acme", "Beta")

    digest = hashlib.sha256(b"acme\x00Acme Corp").digest()
    expected = int.from_bytes(digest, "big") & ((1 << 60) - 1)

    assert first == second == expected
    assert first != other_ws
    assert first != other_id
    assert 0 <= first < (1 << 60)


def test_write_stamps_workspace_source_and_canonical_id():
    driver = _FakeDriver()
    store = _store(driver)
    summary = store.write(
        [{"id": "c1", "label": "Company", "properties": {"name": "Acme"}}],
        [],
        workspace_id="acme",
        source_id="doc-1",
    )

    assert summary["errors"] == []
    assert summary["nodes_created"] == 1
    node_calls = [call for call in driver.calls if "MERGE (n {id: row.vertex_id})" in call[0]]
    assert len(node_calls) == 1
    query, params = node_calls[0]
    assert "SET n:Company" in query
    assert "ON CREATE" not in query
    assert "ON MATCH" not in query
    assert "+=" not in query
    row = params["rows"][0]
    assert row["vertex_id"] == hydradb_vertex_id("acme", "Acme")
    assert row["id"] == row["vertex_id"]
    assert row["_seocho_id"] == "Acme"
    assert row["_workspace_id"] == "acme"
    assert row["_source_id"] == "doc-1"
    assert row["name"] == "Acme"


def test_write_rejects_invalid_labels_and_relationship_types():
    driver = _FakeDriver()
    store = _store(driver)
    summary = store.write(
        [{"id": "x", "label": "Bad Label", "properties": {"name": "X"}}],
        [{"source": "a", "target": "b", "type": "BAD TYPE"}],
        workspace_id="ws",
        source_id="src",
    )
    assert summary["nodes_created"] == 0
    assert summary["relationships_created"] == 0
    assert any("Invalid label" in err for err in summary["errors"])
    assert any("Invalid relationship type" in err for err in summary["errors"])
    assert driver.calls == []


def test_write_groups_relationships_and_uses_canonical_endpoints():
    driver = _FakeDriver()
    store = _store(driver)
    summary = store.write(
        [
            {"id": "p1", "label": "Person", "properties": {"name": "Jane"}},
            {"id": "c1", "label": "Company", "properties": {"name": "Acme"}},
        ],
        [{
            "source": "p1",
            "target": "c1",
            "type": "WORKS_AT",
            "properties": {"role": "CEO"},
        }],
        workspace_id="acme",
        source_id="doc-1",
    )
    assert summary["errors"] == []
    assert summary["relationships_created"] == 1
    rel_calls = [call for call in driver.calls if "MERGE (s)-[r:WORKS_AT]->(d)" in call[0]]
    assert len(rel_calls) == 1
    query, params = rel_calls[0]
    assert "MATCH (s {id: row.source_vertex_id}), (d {id: row.target_vertex_id})" in query
    assert "SET r._source_id = row._source_id" in query
    row = params["rows"][0]
    assert row["source_vertex_id"] == hydradb_vertex_id("acme", "Jane")
    assert row["target_vertex_id"] == hydradb_vertex_id("acme", "Acme")
    assert row["role"] == "CEO"
    assert row["_workspace_id"] == "acme"


def test_write_chunks_unwind_batches_at_1000_and_1024():
    driver = _FakeDriver()
    store = _store(driver, max_batch_size=1000)
    nodes = [
        {"id": f"n{i}", "label": "Company", "properties": {"name": f"Co {i}"}}
        for i in range(1001)
    ]
    store.write(nodes, [], workspace_id="ws", source_id="src")
    node_calls = [call for call in driver.calls if "MERGE (n {id: row.vertex_id})" in call[0]]
    assert [len(call[1]["rows"]) for call in node_calls] == [1000, 1]

    driver = _FakeDriver()
    store = _store(driver, max_batch_size=5000)
    nodes = [
        {"id": f"n{i}", "label": "Company", "properties": {"name": f"Co {i}"}}
        for i in range(1025)
    ]
    store.write(nodes, [], workspace_id="ws", source_id="src")
    node_calls = [call for call in driver.calls if "MERGE (n {id: row.vertex_id})" in call[0]]
    assert [len(call[1]["rows"]) for call in node_calls] == [1024, 1]


def test_query_injects_workspace_id_and_returns_dicts():
    driver = _FakeDriver()
    store = _store(driver)
    rows = store.query(
        "MATCH (n:Company) WHERE n._workspace_id = $workspace_id RETURN n.name AS name",
        params={"limit": 5},
        workspace_id="acme",
    )
    assert rows == [{"ok": True, "workspace_id": "acme"}]
    query, params = driver.calls[0]
    assert params["workspace_id"] == "acme"
    assert params["limit"] == 5
    assert driver.last_database == "default"


def test_query_does_not_overwrite_existing_workspace_param():
    driver = _FakeDriver()
    store = _store(driver)
    store.query(
        "MATCH (n) WHERE n._workspace_id = $workspace_id RETURN n",
        params={"workspace_id": "kept"},
        workspace_id="ignored",
    )
    assert driver.calls[0][1]["workspace_id"] == "kept"


def test_query_enforce_workspace_filter_raises():
    store = _store()
    with pytest.raises(WorkspaceFilterMissingError):
        store.query(
            "MATCH (n:Company) RETURN n.name AS name",
            workspace_id="acme",
            enforce_workspace_filter=True,
        )


def test_execute_write_injects_workspace_and_returns_affected_counts():
    driver = _FakeDriver()
    store = _store(driver)
    summary = store.execute_write(
        "MATCH (n) WHERE n._workspace_id = $workspace_id SET n.flag = true",
        workspace_id="acme",
    )
    assert summary["nodes_affected"] == 2
    assert summary["relationships_affected"] == 1
    assert driver.calls[0][1]["workspace_id"] == "acme"


def test_execute_write_enforce_workspace_filter_raises():
    store = _store()
    with pytest.raises(WorkspaceFilterMissingError):
        store.execute_write(
            "MATCH (n) SET n.flag = true",
            workspace_id="acme",
            enforce_workspace_filter=True,
        )


def test_ensure_constraints_skips_ddl_and_counts_skipped_statements():
    driver = _FakeDriver()
    store = _store(driver)
    ontology = _ontology()
    summary = store.ensure_constraints(ontology)
    expected_skipped = len(ontology.to_cypher_constraints(workspace_scoped=True))
    assert summary == {"success": 0, "skipped": expected_skipped, "errors": []}
    assert expected_skipped > 0
    assert driver.calls == []


def test_ensure_constraints_strict_raises_on_invalid_label():
    store = _store()
    ontology = Ontology(
        name="bad",
        nodes={"Bad Label": NodeDef(properties={"name": P(str, unique=True)})},
        relationships={},
    )
    summary = store.ensure_constraints(ontology, strict=False)
    assert summary["success"] == 0
    assert any("Invalid label" in err for err in summary["errors"])
    with pytest.raises(EnsureConstraintsError):
        store.ensure_constraints(ontology, strict=True)


def test_get_schema_returns_cached_shape_and_empty_on_failure():
    driver = _FakeDriver()
    store = _store(driver, schema_cache_ttl=60.0)
    schema = store.get_schema(workspace_id="acme")
    assert schema["labels"] == ["Company", "Person"]
    assert schema["relationship_types"] == ["WORKS_AT"]
    assert "name" in schema["property_keys"]
    first_call_count = len(driver.calls)
    cached = store.get_schema(workspace_id="acme")
    assert cached == schema
    assert len(driver.calls) == first_call_count

    failing = _FakeDriver()
    failing.fail_schema = True
    empty = _store(failing).get_schema()
    assert empty == {"labels": [], "relationship_types": [], "property_keys": []}


def test_delete_by_source_does_not_use_with_limit_and_scopes_workspace():
    driver = _FakeDriver()
    store = _store(driver)
    summary = store.delete_by_source("doc-1", workspace_id="acme")
    assert summary["nodes_deleted"] == 2
    assert summary["relationships_deleted"] == 1
    assert summary["errors"] == []
    queries = [query for query, _ in driver.calls]
    assert all("WITH" not in query.upper() for query in queries)
    assert all("LIMIT" not in query.upper() for query in queries)
    assert any("DELETE r" in query and "r._workspace_id = $workspace_id" in query for query in queries)
    assert any("DETACH DELETE n" in query and "n._workspace_id = $workspace_id" in query for query in queries)

    driver = _FakeDriver()
    store = _store(driver)
    store.delete_by_source("doc-1")
    queries = [query for query, _ in driver.calls]
    assert all("_workspace_id" not in query for query in queries)


def test_count_by_source_runs_node_and_relationship_counts():
    driver = _FakeDriver()
    store = _store(driver)
    counts = store.count_by_source("doc-1")
    assert counts == {"nodes": 2, "relationships": 1}
    queries = [query for query, _ in driver.calls]
    assert queries[0] == "MATCH (n) WHERE n._source_id = $sid RETURN count(*) AS cnt"
    assert queries[1] == "MATCH ()-[r]->() WHERE r._source_id = $sid RETURN count(*) AS cnt"
    assert driver.calls[0][1]["sid"] == "doc-1"


def test_close_is_idempotent_and_context_manager_closes_driver():
    driver = _FakeDriver()
    store = _store(driver)
    store.close()
    store.close()
    assert driver.close_calls == 1

    driver = _FakeDriver()
    with _store(driver) as store:
        assert isinstance(store, HydraDBGraphStore)
    assert driver.close_calls == 1


def test_env_defaults_and_token_precedence(monkeypatch):
    monkeypatch.setenv("HYDRADB_URI", "bolt://hydradb.example:7687")
    monkeypatch.setenv("HYDRADB_USER", "graph")
    monkeypatch.setenv("HYDRADB_TOKEN", "token-1")
    monkeypatch.setenv("HYDRADB_PASSWORD", "password-1")
    monkeypatch.setenv("HYDRADB_API_KEY", "key-1")
    monkeypatch.setenv("HYDRADB_DATABASE", "tenant")
    store = HydraDBGraphStore(driver=_FakeDriver())
    assert store._uri == "bolt://hydradb.example:7687"
    assert store._user == "graph"
    assert store._password == "token-1"
    assert store._database == "tenant"

    monkeypatch.delenv("HYDRADB_TOKEN")
    store = HydraDBGraphStore(driver=_FakeDriver())
    assert store._password == "password-1"

    store = HydraDBGraphStore(driver=_FakeDriver(), token="explicit")
    assert store._password == "explicit"


def test_package_reexports():
    from seocho.graph_store import HydraDBGraphStore as CompatStore
    from seocho.store import HydraDBGraphStore as StoreExport
    from seocho.store import hydradb_vertex_id as store_vertex_id
    import seocho

    assert CompatStore is HydraDBGraphStore
    assert StoreExport is HydraDBGraphStore
    assert store_vertex_id is hydradb_vertex_id
    assert seocho.HydraDBGraphStore is HydraDBGraphStore
    assert seocho.GraphStore is not None
