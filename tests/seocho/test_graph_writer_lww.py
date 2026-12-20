"""Last-writer-wins-with-timestamps on graph writes (seocho-4rg, Lamport).

Offline: writes stamp _writer_ts/_writer_agent and the MERGE carries the LWW
guard. Live tests use the same disposable DozerDB settings as seochod's
Bolt tests (SEOCHOD_IT_BOLT_URI, SEOCHOD_IT_BOLT_PASSWORD, optional
SEOCHOD_IT_BOLT_USER). Set SEOCHOD_IT_REQUIRE=1 to forbid skipping.
"""

from __future__ import annotations

import os
from uuid import uuid4

import pytest

from seocho.store.graph import Neo4jGraphStore


# --------------------------------------------------------------------------- #
# Offline — stamping + guard wiring (mock driver, no DB)
# --------------------------------------------------------------------------- #

class _FakeCounters:
    def __init__(self, nodes_created=0, relationships_created=0):
        self.nodes_created = nodes_created
        self.relationships_created = relationships_created


class _FakeSummary:
    def __init__(self, counters):
        self.counters = counters


class _Rec:
    def __init__(self):
        self.calls = []

    def run(self, query, **params):
        self.calls.append((query, params))

        class _R:
            def single(self_inner):
                return None

            def __iter__(self_inner):
                return iter([])

            def consume(self_inner):
                # write() now reads real server counters; the bare fake reports
                # zero created (tests here assert query shape, not counts).
                return _FakeSummary(_FakeCounters())

        return _R()


class _SessCtx:
    def __init__(self, rec):
        self._rec = rec

    def __enter__(self):
        return self._rec

    def __exit__(self, *a):
        return False


class _FakeDriver:
    def __init__(self):
        self.rec = _Rec()

    def session(self, database=None, **kw):
        return _SessCtx(self.rec)

    def close(self):
        pass


def _store_with_fake():
    store = Neo4jGraphStore("bolt://unit-test:7687", "neo4j", "p")
    store._driver = _FakeDriver()
    return store


def test_node_write_stamps_writer_ts_and_lww_guard():
    store = _store_with_fake()
    store.write(
        [{"id": "c1", "label": "Company", "properties": {"name": "ACME"}}],
        [],
        database="testdb",
        source_id="src1",
    )
    node_calls = [c for c in store._driver.rec.calls if "MERGE (n:" in c[0]]
    assert node_calls, "no node MERGE issued"
    query, params = node_calls[0]
    # LWW guard present in the Cypher
    assert "_writer_ts" in query and "CASE WHEN" in query and "ELSE {}" in query
    # incoming row carries a writer timestamp + agent
    row = params["rows"][0]
    assert isinstance(row["props"]["_writer_ts"], float)
    assert row["props"]["_writer_agent"] == "src1"


def test_relationship_write_is_lww_guarded():
    store = _store_with_fake()
    store.write(
        [{"id": "a", "label": "Company", "properties": {}},
         {"id": "b", "label": "Company", "properties": {}}],
        [{"source": "a", "target": "b", "type": "REPORTED", "properties": {}}],
        database="testdb",
        source_id="src1",
    )
    rel_calls = [c for c in store._driver.rec.calls if "MERGE (a)-[r:" in c[0]]
    assert rel_calls, "no rel MERGE issued"
    query, params = rel_calls[0]
    assert "r._writer_ts" in query and "CASE WHEN" in query
    assert params["rows"][0]["props"]["_writer_ts"] is not None


def test_relationship_write_uses_typed_endpoints_when_declared():
    store = _store_with_fake()
    store.write(
        [
            {"id": "a", "label": "Company", "properties": {}},
            {"id": "b", "label": "Metric", "properties": {}},
        ],
        [
            {
                "source": "a",
                "source_label": "Company",
                "target": "b",
                "target_label": "Metric",
                "type": "REPORTED",
                "properties": {},
            }
        ],
        database="testdb",
        source_id="src1",
    )
    rel_calls = [c for c in store._driver.rec.calls if "MERGE (a)-[r:" in c[0]]
    # endpoints are workspace-scoped (review #6): a rel never bridges two tenants' nodes
    assert ("MATCH (a:Company {id: row.src, _workspace_id: $ws}), "
            "(b:Metric {id: row.tgt, _workspace_id: $ws})") in rel_calls[0][0]


# --------------------------------------------------------------------------- #
# Live (DozerDB) — timestamp ordering in a single workspace
# --------------------------------------------------------------------------- #

@pytest.mark.integration
@pytest.mark.parametrize(
    ("seed_ts", "expected"), [(0.0, "new"), (9e18, "keep")], ids=["fresh", "stale"]
)
def test_graph_writer_timestamp_order_live(
    monkeypatch: pytest.MonkeyPatch, seed_ts: float, expected: str
) -> None:
    uri = os.getenv("SEOCHOD_IT_BOLT_URI")
    password = os.getenv("SEOCHOD_IT_BOLT_PASSWORD")
    if not uri or not password:
        message = "set SEOCHOD_IT_BOLT_URI and SEOCHOD_IT_BOLT_PASSWORD for a disposable DozerDB"
        if os.getenv("SEOCHOD_IT_REQUIRE") == "1":
            pytest.fail(message)
        pytest.skip(message)
    # Exercise the Python writer even on hosts configured for seochod.
    monkeypatch.delenv("SEOCHO_RUST_PROJECTOR_SOCKET", raising=False)
    nid = f"lww_{uuid4().hex}"
    workspace = "lww-test"
    db = "neo4j"
    with Neo4jGraphStore(uri, os.getenv("SEOCHOD_IT_BOLT_USER", "neo4j"), password) as store:
        with store._driver.session(database=db) as session:
            try:
                session.run(
                    "CREATE (:_LWWTest {id:$id, _workspace_id:$ws, _writer_ts:$ts, v:'keep'})",
                    id=nid, ws=workspace, ts=seed_ts,
                ).consume()
                result = store.write(
                    [{"id": nid, "label": "_LWWTest", "properties": {"v": "new"}}],
                    [], database=db, workspace_id=workspace, source_id="lww",
                )
                assert result["errors"] == []
                assert result["nodes_created"] == 0
                # Match on the unique test ID alone to catch a second workspace.
                row = session.run(
                    "MATCH (n:_LWWTest {id:$id}) RETURN n._workspace_id AS ws, n.v AS v",
                    id=nid,
                ).single(strict=True)
                assert (row["ws"], row["v"]) == (workspace, expected)
            finally:
                session.run("MATCH (n:_LWWTest {id:$id}) DELETE n", id=nid).consume()


# --------------------------------------------------------------------------- #
# issue #183 — multi-document provenance (_sources accumulation + safe delete)
# --------------------------------------------------------------------------- #

def test_node_write_accumulates_sources_outside_lww_guard():
    store = _store_with_fake()
    store.write(
        [{"id": "c1", "label": "Company", "properties": {"name": "ACME"}}],
        [],
        database="testdb",
        source_id="doc-a",
    )
    node_calls = [c for c in store._driver.rec.calls if "MERGE (n:" in c[0]]
    query, _params = node_calls[0]
    # _sources accumulation is a separate SET after the LWW-guarded one:
    # NULL -> seed list, missing -> append, present -> keep (idempotent).
    assert "SET n._sources = CASE WHEN n._sources IS NULL" in query
    assert "n._sources + row.props._source_id" in query


def test_rel_write_accumulates_sources():
    store = _store_with_fake()
    store.write(
        [{"id": "a", "label": "Company", "properties": {}},
         {"id": "b", "label": "Company", "properties": {}}],
        [{"source": "a", "target": "b", "type": "REPORTED", "properties": {}}],
        database="testdb",
        source_id="doc-a",
    )
    rel_calls = [c for c in store._driver.rec.calls if "MERGE (a)-[r:" in c[0]]
    query, _params = rel_calls[0]
    assert "SET r._sources = CASE WHEN r._sources IS NULL" in query


def test_delete_by_source_retires_before_deleting():
    store = _store_with_fake()
    store.delete_by_source("doc-a", database="testdb")
    calls = [q for q, _ in store._driver.rec.calls]
    retire = [q for q in calls if "SET n._sources = rest" in q]
    delete = [q for q in calls if "DETACH DELETE n" in q]
    assert retire, "no retire pass issued"
    assert delete, "no delete pass issued"
    # retire only touches multi-source nodes; delete only sole-source/legacy
    assert "size([s IN n._sources WHERE s <> $sid]) > 0" in retire[0]
    assert "size([s IN n._sources WHERE s <> $sid]) = 0" in delete[0]
    assert "n._sources IS NULL AND n._source_id = $sid" in delete[0]
    # retire runs before delete
    assert calls.index(retire[0]) < calls.index(delete[0])


# --------------------------------------------------------------------------- #
# seocho-uxs.1 — merge_conflicts surfacing on the node MERGE
# --------------------------------------------------------------------------- #

class _ConflictRec(_Rec):
    """Fake whose node-MERGE returns one conflict record."""

    def run(self, query, **params):
        self.calls.append((query, params))
        is_node_merge = "MERGE (n:" in query and "RETURN row.id AS id" in query

        class _R:
            def single(self_inner):
                return None

            def __iter__(self_inner):
                if is_node_merge:
                    return iter([
                        {"id": "c1", "conflicts": [
                            {"property": "value", "existing": "2.1B", "incoming": "96.8B"}
                        ]}
                    ])
                return iter([])

            def consume(self_inner):
                return _FakeSummary(_FakeCounters(nodes_created=1 if is_node_merge else 0))

        return _R()


def test_node_merge_query_computes_and_returns_conflicts():
    store = _store_with_fake()
    store.write(
        [{"id": "c1", "label": "Company", "properties": {"name": "ACME", "value": "96.8B"}}],
        [], database="testdb", source_id="doc-b",
    )
    node_calls = [c for c in store._driver.rec.calls if "MERGE (n:" in c[0]]
    query = node_calls[0][0]
    # conflict pre-SET capture + RETURN are wired into the batch query
    assert "_conflicts" in query and "RETURN row.id AS id" in query
    assert "k <> 'id'" in query and "NOT k STARTS WITH '_'" in query


def test_merge_conflicts_collected_into_summary():
    store = Neo4jGraphStore("bolt://unit-test:7687", "neo4j", "p")
    store._driver = _FakeDriver()
    store._driver.rec = _ConflictRec()
    summary = store.write(
        [{"id": "c1", "label": "Company", "properties": {"name": "ACME", "value": "96.8B"}}],
        [], database="testdb", source_id="doc-b",
    )
    assert summary["merge_conflicts"] == [
        {"label": "Company", "key": "c1", "property": "value",
         "existing": "2.1B", "incoming": "96.8B", "source_id": "doc-b"}
    ]
    assert summary["nodes_created"] == 1
