"""HydraDB graph store — Bolt backend with caller-supplied integer vertex IDs.

HydraDB speaks Cypher over the Neo4j Bolt protocol, so this adapter reuses
the ``neo4j`` driver already used by :class:`~seocho.store.graph.Neo4jGraphStore`.
It does not add a new package dependency.

HydraDB requires a non-negative integer ``id`` on every vertex, has no
auto-generated IDs, and rejects several Neo4j write/schema forms
(``ON CREATE`` / ``ON MATCH``, ``SET n += map``, ``CREATE CONSTRAINT``,
``CALL db.labels()``). Writes therefore MERGE on a deterministic 60-bit
integer derived from ``(workspace_id, canonical_id)`` and keep the original
string identity on ``_seocho_id``.
"""

from __future__ import annotations

import hashlib
import logging
import os
import time
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from seocho.cypher_ident import is_valid_identifier
from seocho.ontology import Ontology
from seocho.store.graph import (
    EnsureConstraintsError,
    GraphStore,
    _is_property_value,
    enforce_read_workspace_scope,
    prepare_read_parameters,
)

logger = logging.getLogger(__name__)

_VERTEX_ID_BITS = 60
_VERTEX_ID_MASK = (1 << _VERTEX_ID_BITS) - 1
_HYDRADB_UNWIND_MAX = 1024
_DEFAULT_URI = "bolt://localhost:7687"
_DEFAULT_USER = "hydradb"
_DEFAULT_DATABASE = "default"


def hydradb_vertex_id(workspace_id: str, canonical_id: str) -> int:
    """Return a deterministic non-negative 60-bit vertex ID.

    HydraDB requires every vertex to carry a caller-supplied integer ``id``.
    The ID is the SHA-256 of ``workspace_id``, a NUL separator, and the
    canonical string ID, masked to 60 bits so it stays inside a signed
    64-bit integer.
    """
    payload = f"{workspace_id}\x00{canonical_id}".encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest, "big") & _VERTEX_ID_MASK


def _chunked(rows: Sequence[Dict[str, Any]], size: int) -> Iterable[List[Dict[str, Any]]]:
    for start in range(0, len(rows), size):
        yield list(rows[start:start + size])


def _token_from_env() -> str:
    return (
        os.environ.get("HYDRADB_TOKEN")
        or os.environ.get("HYDRADB_PASSWORD")
        or os.environ.get("HYDRADB_API_KEY")
        or ""
    )


def _valid_property_map(raw: Any, errors: List[str], owner: str) -> Dict[str, Any]:
    props: Dict[str, Any] = {}
    for key, value in dict(raw or {}).items():
        if not is_valid_identifier(str(key)):
            errors.append(f"{owner}: invalid property key: {key}")
            continue
        if not _is_property_value(value):
            continue
        props[str(key)] = value
    return props


class HydraDBGraphStore(GraphStore):
    """Graph store backed by HydraDB over Bolt.

    Parameters
    ----------
    uri:
        Bolt URI. Defaults to ``HYDRADB_URI`` or ``bolt://localhost:7687``.
    user:
        Bolt user. Defaults to ``HYDRADB_USER`` or ``hydradb``.
    password:
        Bolt password. When omitted, the Bearer token is read from
        ``HYDRADB_TOKEN``, then ``HYDRADB_PASSWORD``, then ``HYDRADB_API_KEY``.
    database:
        HydraDB database name. Defaults to ``HYDRADB_DATABASE`` or ``default``.
    token:
        Optional Bearer token. When set, it is passed as the Bolt password.
    max_batch_size:
        Requested UNWIND batch size. HydraDB caps UNWIND at 1024 rows, so
        the effective size is ``min(max_batch_size, 1024)``.
    driver:
        Optional Bolt driver. Tests inject a fake driver here so no network
        connection is opened.
    schema_cache_ttl:
        Seconds to cache ``get_schema`` results.
    """

    def __init__(
        self,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        *,
        database: Optional[str] = None,
        token: Optional[str] = None,
        max_batch_size: int = 1000,
        driver: Any = None,
        schema_cache_ttl: float = 60.0,
    ) -> None:
        self._uri = uri if uri is not None else os.environ.get("HYDRADB_URI", _DEFAULT_URI)
        self._user = user if user is not None else os.environ.get("HYDRADB_USER", _DEFAULT_USER)
        if token is not None:
            resolved_password = token
        elif password is not None:
            resolved_password = password
        else:
            resolved_password = _token_from_env()
        self._password = resolved_password
        self._database = (
            database
            if database is not None
            else os.environ.get("HYDRADB_DATABASE", _DEFAULT_DATABASE)
        )
        self._max_batch_size = max(1, int(max_batch_size))
        self._schema_cache_ttl = float(schema_cache_ttl)
        self._schema_cache: Dict[str, Dict[str, Any]] = {}
        self._schema_cache_ts: Dict[str, float] = {}
        self._closed = False

        if driver is not None:
            self._driver = driver
            return

        try:
            from neo4j import GraphDatabase
        except ImportError as exc:
            raise ImportError(
                "HydraDBGraphStore requires the 'neo4j' package. "
                "Install it with: pip install neo4j"
            ) from exc

        self._driver = GraphDatabase.driver(
            self._uri, auth=(self._user, self._password)
        )

    def _resolve_database(self, database: Optional[str]) -> str:
        return database if database is not None else self._database

    def _batch_size(self) -> int:
        return min(self._max_batch_size, _HYDRADB_UNWIND_MAX)

    def _session(self, database: Optional[str] = None) -> Any:
        return self._driver.session(database=self._resolve_database(database))

    @staticmethod
    def _schema_cache_key(database: str, workspace_id: str = "default") -> str:
        return f"{database}::{workspace_id or 'default'}"

    def invalidate_schema_cache(
        self,
        database: Optional[str] = None,
        *,
        workspace_id: Optional[str] = None,
    ) -> None:
        if database is None and workspace_id is None:
            self._schema_cache.clear()
            self._schema_cache_ts.clear()
            return
        if database is not None and workspace_id is not None:
            key = self._schema_cache_key(database, workspace_id)
            self._schema_cache.pop(key, None)
            self._schema_cache_ts.pop(key, None)
            return
        if database is not None:
            prefix = f"{database}::"
            for key in [k for k in self._schema_cache if k.startswith(prefix)]:
                self._schema_cache.pop(key, None)
                self._schema_cache_ts.pop(key, None)

    def write(
        self,
        nodes: Sequence[Dict[str, Any]],
        relationships: Sequence[Dict[str, Any]],
        *,
        database: Optional[str] = None,
        workspace_id: str = "default",
        source_id: str = "",
    ) -> Dict[str, Any]:
        summary: Dict[str, Any] = {
            "nodes_created": 0,
            "relationships_created": 0,
            "errors": [],
        }
        db = self._resolve_database(database)
        batch_size = self._batch_size()

        canonical_ids: Dict[str, str] = {}
        nodes_by_group: Dict[Tuple[str, Tuple[str, ...]], List[Dict[str, Any]]] = {}
        for node in nodes:
            label = str(node.get("label", "Entity"))
            if not is_valid_identifier(label):
                summary["errors"].append(f"Invalid label: {label}")
                continue
            props = _valid_property_map(
                node.get("properties", {}),
                summary["errors"],
                f"Node {node.get('id', '')}",
            )
            original_id = str(node.get("id", ""))
            canonical_id = str(
                props.get("name") or original_id or props.get("id", "")
            )
            if original_id:
                canonical_ids[original_id] = canonical_id
            vertex_id = hydradb_vertex_id(workspace_id, canonical_id)
            props["_source_id"] = source_id
            props["_workspace_id"] = workspace_id
            props["_seocho_id"] = canonical_id
            if "name" not in props and canonical_id:
                props["name"] = canonical_id
            # HydraDB vertex identity is the integer id; keep the canonical
            # string on _seocho_id so later reads can recover the SDK key.
            props["id"] = vertex_id
            row = dict(props)
            row["vertex_id"] = vertex_id
            prop_keys = tuple(sorted(props))
            nodes_by_group.setdefault((label, prop_keys), []).append(row)

        rels_by_group: Dict[Tuple[str, Tuple[str, ...]], List[Dict[str, Any]]] = {}
        for rel in relationships:
            rtype = str(rel.get("type", "RELATED_TO"))
            if not is_valid_identifier(rtype):
                summary["errors"].append(f"Invalid relationship type: {rtype}")
                continue
            props = _valid_property_map(
                rel.get("properties", {}),
                summary["errors"],
                f"Rel {rel.get('source', '')}-[{rtype}]->{rel.get('target', '')}",
            )
            props["_source_id"] = source_id
            props["_workspace_id"] = workspace_id
            source = canonical_ids.get(str(rel.get("source", "")), str(rel.get("source", "")))
            target = canonical_ids.get(str(rel.get("target", "")), str(rel.get("target", "")))
            row = dict(props)
            row["source_vertex_id"] = hydradb_vertex_id(workspace_id, source)
            row["target_vertex_id"] = hydradb_vertex_id(workspace_id, target)
            prop_keys = tuple(sorted(props))
            rels_by_group.setdefault((rtype, prop_keys), []).append(row)

        with self._session(db) as session:
            for (label, prop_keys), rows in nodes_by_group.items():
                set_clause = ", ".join(
                    [f"n:{label}"] + [f"n.{key} = row.{key}" for key in prop_keys]
                )
                query = (
                    "UNWIND $rows AS row MERGE (n {id: row.vertex_id}) "
                    f"SET {set_clause}"
                )
                for batch in _chunked(rows, batch_size):
                    try:
                        result = session.run(query, {"rows": batch})
                        summary["nodes_created"] += self._counter(
                            result, "nodes_created", len(batch)
                        )
                    except Exception as exc:
                        summary["errors"].append(f"Node batch {label}: {exc}")

            for (rtype, prop_keys), rows in rels_by_group.items():
                query = (
                    "UNWIND $rows AS row "
                    "MATCH (s {id: row.source_vertex_id}), "
                    "(d {id: row.target_vertex_id}) "
                    f"MERGE (s)-[r:{rtype}]->(d)"
                )
                if prop_keys:
                    query += " SET " + ", ".join(
                        f"r.{key} = row.{key}" for key in prop_keys
                    )
                for batch in _chunked(rows, batch_size):
                    try:
                        result = session.run(query, {"rows": batch})
                        summary["relationships_created"] += self._counter(
                            result, "relationships_created", len(batch)
                        )
                    except Exception as exc:
                        summary["errors"].append(
                            f"Rel batch {rtype}: {exc}"
                        )

        if summary["nodes_created"] or summary["relationships_created"]:
            self.invalidate_schema_cache(db, workspace_id=workspace_id)
        return summary

    @staticmethod
    def _counter(result: Any, attr: str, fallback: int) -> int:
        try:
            counters = result.consume().counters
            value = getattr(counters, attr, None)
            if value is None:
                return fallback
            return int(value)
        except Exception:
            return fallback

    def query(
        self,
        cypher: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        database: Optional[str] = None,
        workspace_id: Optional[str] = None,
        enforce_workspace_filter: bool = False,
    ) -> List[Dict[str, Any]]:
        merged_params = prepare_read_parameters(
            cypher,
            params=params,
            workspace_id=workspace_id,
            enforce_workspace_filter=enforce_workspace_filter,
        )
        with self._session(database) as session:
            result = session.run(cypher, merged_params)
            return [dict(record) for record in result]

    def execute_write(
        self,
        cypher: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        database: Optional[str] = None,
        workspace_id: Optional[str] = None,
        enforce_workspace_filter: bool = False,
    ) -> Dict[str, Any]:
        merged_params = dict(params or {})
        if workspace_id is not None and "workspace_id" not in merged_params:
            merged_params["workspace_id"] = workspace_id
        if enforce_workspace_filter:
            enforce_read_workspace_scope(cypher)
        with self._session(database) as session:
            result = session.run(cypher, merged_params)
            counters = result.consume().counters
        return {
            "nodes_affected": (
                getattr(counters, "nodes_created", 0)
                + getattr(counters, "nodes_deleted", 0)
            ),
            "relationships_affected": (
                getattr(counters, "relationships_created", 0)
                + getattr(counters, "relationships_deleted", 0)
            ),
        }

    def ensure_constraints(
        self,
        ontology: Ontology,
        *,
        database: Optional[str] = None,
        strict: bool = False,
        transactional: bool = False,
    ) -> Dict[str, Any]:
        del database, transactional  # HydraDB has no Cypher schema DDL.
        errors: List[str] = []
        skipped = 0
        if ontology is not None:
            for label in getattr(ontology, "nodes", {}) or {}:
                if not is_valid_identifier(str(label)):
                    errors.append(f"Invalid label: {label}")
            for rtype in getattr(ontology, "relationships", {}) or {}:
                if not is_valid_identifier(str(rtype)):
                    errors.append(f"Invalid relationship type: {rtype}")
            try:
                skipped = len(ontology.to_cypher_constraints(workspace_scoped=True))
            except Exception as exc:
                errors.append(f"ontology constraint enumeration failed: {exc}")
                skipped = len(getattr(ontology, "nodes", {}) or {})
        summary = {"success": 0, "skipped": skipped, "errors": errors}
        if strict and errors:
            raise EnsureConstraintsError(summary)
        return summary

    def get_schema(
        self,
        *,
        database: Optional[str] = None,
        workspace_id: str = "default",
    ) -> Dict[str, Any]:
        db = self._resolve_database(database)
        key = self._schema_cache_key(db, workspace_id)
        now = time.monotonic()
        cached_ts = self._schema_cache_ts.get(key, 0.0)
        if key in self._schema_cache and (now - cached_ts) < self._schema_cache_ttl:
            return self._schema_cache[key]

        empty = {"labels": [], "relationship_types": [], "property_keys": []}
        try:
            with self._session(db) as session:
                labels = self._probe_labels(session, workspace_id)
                rel_types = self._probe_relationship_types(session, workspace_id)
                prop_keys = self._probe_property_keys(session, workspace_id)
            schema = {
                "labels": labels,
                "relationship_types": rel_types,
                "property_keys": prop_keys,
            }
            self._schema_cache[key] = schema
            self._schema_cache_ts[key] = now
            return schema
        except Exception as exc:
            logger.warning("get_schema failed for database '%s': %s", db, exc)
            return empty

    def _probe_labels(self, session: Any, workspace_id: str) -> List[str]:
        queries = (
            "MATCH (n) WHERE n._workspace_id = $workspace_id "
            "RETURN labels(n) AS labels",
            "MATCH (n) RETURN labels(n) AS labels",
        )
        return self._collect_nested(session, queries, "labels", workspace_id)

    def _probe_relationship_types(self, session: Any, workspace_id: str) -> List[str]:
        queries = (
            "MATCH (a)-[r]->(b) WHERE r._workspace_id = $workspace_id "
            "RETURN type(r) AS relationship_type",
            "MATCH (a)-[r]->(b) RETURN type(r) AS relationship_type",
        )
        found: List[str] = []
        seen = set()
        for query in queries:
            try:
                result = session.run(query, {"workspace_id": workspace_id})
                for record in result:
                    value = dict(record).get("relationship_type")
                    if value and value not in seen:
                        seen.add(value)
                        found.append(str(value))
                return found
            except Exception as exc:
                logger.debug("relationship type probe failed: %s", exc)
        return []

    def _probe_property_keys(self, session: Any, workspace_id: str) -> List[str]:
        queries = (
            "MATCH (n) WHERE n._workspace_id = $workspace_id "
            "RETURN keys(n) AS keys",
            "MATCH (n) RETURN keys(n) AS keys",
        )
        return self._collect_nested(session, queries, "keys", workspace_id)

    @staticmethod
    def _collect_nested(
        session: Any,
        queries: Sequence[str],
        field: str,
        workspace_id: str,
    ) -> List[str]:
        found: List[str] = []
        seen = set()
        for query in queries:
            try:
                result = session.run(query, {"workspace_id": workspace_id})
                for record in result:
                    values = dict(record).get(field) or []
                    if isinstance(values, str):
                        values = [values]
                    for value in values:
                        if value and value not in seen:
                            seen.add(value)
                            found.append(str(value))
                return found
            except Exception as exc:
                logger.debug("%s probe failed: %s", field, exc)
        return []

    def delete_by_source(
        self,
        source_id: str,
        *,
        database: Optional[str] = None,
        workspace_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        summary: Dict[str, Any] = {
            "nodes_deleted": 0,
            "relationships_deleted": 0,
            "errors": [],
        }
        params: Dict[str, Any] = {"sid": source_id}
        rel_where = "r._source_id = $sid"
        node_where = "n._source_id = $sid"
        if workspace_id is not None:
            params["workspace_id"] = workspace_id
            rel_where += " AND r._workspace_id = $workspace_id"
            node_where += " AND n._workspace_id = $workspace_id"

        # HydraDB WITH is pass-through only, so deletes cannot page with
        # WITH ... LIMIT the way Neo4jGraphStore does.
        rel_count_q = f"MATCH ()-[r]->() WHERE {rel_where} RETURN count(*) AS cnt"
        rel_delete_q = f"MATCH ()-[r]->() WHERE {rel_where} DELETE r"
        node_count_q = f"MATCH (n) WHERE {node_where} RETURN count(*) AS cnt"
        node_delete_q = f"MATCH (n) WHERE {node_where} DETACH DELETE n"

        with self._session(database) as session:
            try:
                summary["relationships_deleted"] = self._count_then_run(
                    session, rel_count_q, rel_delete_q, params
                )
            except Exception as exc:
                summary["errors"].append(f"Rel delete: {exc}")
            try:
                summary["nodes_deleted"] = self._count_then_run(
                    session, node_count_q, node_delete_q, params
                )
            except Exception as exc:
                summary["errors"].append(f"Node delete: {exc}")

        if summary["nodes_deleted"] or summary["relationships_deleted"]:
            self.invalidate_schema_cache(
                self._resolve_database(database),
                workspace_id=workspace_id,
            )
        return summary

    @staticmethod
    def _count_then_run(
        session: Any,
        count_query: str,
        write_query: str,
        params: Dict[str, Any],
    ) -> int:
        result = session.run(count_query, params)
        record = result.single()
        count = 0
        if record is not None:
            data = dict(record)
            count = int(data.get("cnt", 0) or 0)
        session.run(write_query, params)
        return count

    def count_by_source(
        self,
        source_id: str,
        *,
        database: Optional[str] = None,
    ) -> Dict[str, int]:
        params = {"sid": source_id}
        with self._session(database) as session:
            node_result = session.run(
                "MATCH (n) WHERE n._source_id = $sid RETURN count(*) AS cnt",
                params,
            )
            node_record = node_result.single()
            rel_result = session.run(
                "MATCH ()-[r]->() WHERE r._source_id = $sid RETURN count(*) AS cnt",
                params,
            )
            rel_record = rel_result.single()
        node_count = int(dict(node_record).get("cnt", 0) or 0) if node_record else 0
        rel_count = int(dict(rel_record).get("cnt", 0) or 0) if rel_record else 0
        return {"nodes": node_count, "relationships": rel_count}

    def close(self) -> None:
        if not getattr(self, "_closed", True):
            self._closed = True
            driver = getattr(self, "_driver", None)
            if driver is not None:
                driver.close()

    def __enter__(self) -> "HydraDBGraphStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def __repr__(self) -> str:
        return f"HydraDBGraphStore(uri={self._uri!r}, database={self._database!r})"
