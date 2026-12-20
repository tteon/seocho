"""Multi-instance graph connector utilities."""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional, Tuple

from neo4j import GraphDatabase
from seocho.query.query_proxy import coerce_query_records
from seocho.store.graph import prepare_read_parameters

from .config import (
    GraphTarget,
    NEO4J_PASSWORD,
    NEO4J_URI,
    NEO4J_USER,
    db_registry,
    graph_registry,
)

logger = logging.getLogger(__name__)


class MultiGraphConnector:
    """Execute Cypher against graph-scoped Neo4j/DozerDB targets."""

    def __init__(
        self,
        default_uri: str = NEO4J_URI,
        default_user: str = NEO4J_USER,
        default_password: str = NEO4J_PASSWORD,
    ):
        self._default_uri = default_uri
        self._default_user = default_user
        self._default_password = default_password
        self._drivers: Dict[Tuple[str, str, str], Any] = {}

    def resolve_target(
        self,
        *,
        graph_id: Optional[str] = None,
        database: Optional[str] = None,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
    ) -> GraphTarget:
        if graph_id is not None:
            target = graph_registry.get_graph(graph_id)
            if target is None:
                raise ValueError(
                    f"Invalid graph '{graph_id}'. Valid options: {graph_registry.list_graph_ids()}"
                )
            if database is not None and database != target.database:
                raise ValueError(f"Graph '{graph_id}' does not match database '{database}'.")
            return target

        if database is None:
            database = "neo4j"
        if not db_registry.is_valid(database):
            raise ValueError(
                f"Invalid database '{database}'. Valid options: {db_registry.list_databases()}"
            )

        default_target = graph_registry.find_by_database(database) if uri is None else None
        if default_target is not None and uri is None and user is None and password is None:
            return default_target

        return GraphTarget(
            graph_id=graph_id or database,
            database=database,
            uri=uri or self._default_uri,
            user=user or self._default_user,
            password=password or self._default_password,
            ontology_id=graph_id or database,
            vocabulary_profile="vocabulary.v2",
            description=f"Direct database target for '{database}'.",
        )

    def run_cypher(
        self,
        query: str,
        database: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        graph_id: Optional[str] = None,
        uri: Optional[str] = None,
        user: Optional[str] = None,
        password: Optional[str] = None,
        *,
        read_only: bool = False,
    ) -> str:
        try:
            target = self.resolve_target(
                graph_id=graph_id,
                database=database,
                uri=uri,
                user=user,
                password=password,
            )
            driver = self._get_driver(target.uri, target.user, target.password)
            options = {"default_access_mode": "READ"} if read_only else {}
            with driver.session(database=target.database, **options) as session:
                result = session.run(query, parameters=(params or {}))
                data = [record.data() for record in result]
                return json.dumps(data)
        except Exception as exc:
            scope = graph_id or database or "neo4j"
            logger.error("Error executing Cypher in '%s': %s", scope, exc)
            return f"Error executing Cypher in '{scope}': {exc}"

    def query(
        self,
        cypher: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        database: Optional[str] = None,
        graph_id: Optional[str] = None,
        workspace_id: Optional[str] = None,
        enforce_workspace_filter: bool = False,
    ) -> list[Dict[str, Any]]:
        """Bind the proxy's trusted workspace before selecting a driver.

        Enforced reads check simple MATCH patterns and request a READ session.
        These checks cannot authorize a graph or isolate arbitrary Cypher.
        """
        options: Dict[str, Any] = {}
        if graph_id is not None:
            options["graph_id"] = graph_id
        elif database is None:
            database = "neo4j"
        if workspace_id is not None or enforce_workspace_filter:
            params = prepare_read_parameters(
                cypher, params=params, workspace_id=workspace_id,
                enforce_workspace_filter=enforce_workspace_filter, runtime=True,
            )
        if enforce_workspace_filter:
            options["read_only"] = True

        raw = self.run_cypher(
            query=cypher,
            database=database,
            params=params,
            **options,
        )
        return coerce_query_records(
            raw,
            database=database or graph_id or "neo4j",
            cypher=cypher,
            source=self.__class__.__name__,
        )

    def close(self) -> None:
        for driver in self._drivers.values():
            try:
                driver.close()
            except Exception:
                logger.debug("Failed to close graph driver cleanly.", exc_info=True)
        self._drivers.clear()

    def _get_driver(self, uri: str, user: str, password: str):
        key = (uri, user, password)
        if key not in self._drivers:
            self._drivers[key] = GraphDatabase.driver(uri, auth=(user, password))
        return self._drivers[key]
