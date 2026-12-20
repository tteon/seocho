from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, List, Optional

from extraction.agent_factory import AgentFactory as DebateAgentFactory
from extraction.config import GraphTarget, db_registry, graph_registry
from extraction.database_manager import DatabaseManager
from extraction.fulltext_index import FulltextIndexManager
from extraction.graph_connector import MultiGraphConnector
from runtime.memory_service import GraphMemoryService
from extraction.platform_agents import (
    BackendSpecialistAgent,
    FrontendSpecialistAgent,
    PlatformSessionStore,
)
from runtime.runtime_ingest import RuntimeRawIngestor
from extraction.semantic_query_flow import SemanticAgentFlow
from extraction.shared_memory import SharedMemory
from seocho.query.agent_factory import (
    AgentConfig as SemanticFlowAgentConfig,
    AgentFactory as SemanticFlowAgentFactory,
)
from seocho.query.query_proxy import QueryProxy, QueryRequest

logger = logging.getLogger(__name__)


@dataclass
class ServerContext:
    user_id: str
    workspace_id: str = "default"
    trace_path: List[str] = field(default_factory=list)
    last_query: str = ""
    shared_memory: Optional[SharedMemory] = None
    allowed_databases: List[str] = field(default_factory=list)
    max_turns: int = 10
    tool_budget: int = 4
    tool_invocations: int = 0
    semantic_agent_flow: Optional[Any] = None
    reasoning_cycle: dict[str, Any] = field(default_factory=dict)
    allowed_graph_ids: Optional[List[str]] = None
    semantic_flows_by_graph: dict[str, Any] = field(default_factory=dict)

    def log_activity(self, agent_name: str) -> None:
        if not self.trace_path or self.trace_path[-1] != agent_name:
            self.trace_path.append(agent_name)

    def can_query_database(self, database: str) -> bool:
        if not self.allowed_databases:
            return True
        return database in self.allowed_databases

    def consume_tool_budget(self) -> bool:
        if self.tool_invocations >= self.tool_budget:
            return False
        self.tool_invocations += 1
        return True


class Neo4jConnector(MultiGraphConnector):
    """Backward-compatible alias for the multi-instance graph connector."""

    def get_schema(self, database: str, *, graph_id: Optional[str] = None) -> str:
        target = self.resolve_target(database=database, graph_id=graph_id)
        driver = self._get_driver(target.uri, target.user, target.password)
        return DatabaseManager._schema_info_from_driver(
            driver, target.database, graph_id=target.graph_id,
            ontology_id=target.ontology_id, vocabulary_profile=target.vocabulary_profile,
            description=target.description,
        )


@dataclass
class ScopedSemanticReader:
    """Bind database-only semantic reads to the graph selected for each database."""

    proxy: QueryProxy
    workspace_id: str
    targets: dict[str, GraphTarget]

    def query(
        self, cypher: str, *, database: str, params: Optional[dict[str, Any]] = None
    ) -> list[dict[str, Any]]:
        target = self.targets.get(database)
        if target is None:
            raise ValueError(f"Database '{database}' is outside the allowed graph scope.")
        return self.proxy.query(QueryRequest(
            cypher=cypher,
            workspace_id=self.workspace_id,
            database=database,
            graph_id=target.graph_id,
            ontology_profile=target.vocabulary_profile,
            params=params,
        ))


_neo4j_conn: Optional[Neo4jConnector] = None
_db_manager: Optional[DatabaseManager] = None
_agent_factory: Optional[DebateAgentFactory] = None
_vector_store: Optional[object] = None
_semantic_flow_factory: Optional[SemanticFlowAgentFactory] = None
_semantic_agent_flow: Optional[SemanticAgentFlow] = None
_graph_query_proxy: Optional[QueryProxy] = None
_fulltext_index_manager: Optional[FulltextIndexManager] = None
_platform_session_store: Optional[PlatformSessionStore] = None
_backend_specialist_agent: Optional[BackendSpecialistAgent] = None
_frontend_specialist_agent: Optional[FrontendSpecialistAgent] = None
_runtime_raw_ingestor: Optional[RuntimeRawIngestor] = None
_memory_service: Optional[GraphMemoryService] = None


def get_neo4j_connector_service() -> Neo4jConnector:
    global _neo4j_conn
    if _neo4j_conn is None:
        _neo4j_conn = Neo4jConnector()
    return _neo4j_conn


def get_db_manager_service() -> DatabaseManager:
    global _db_manager
    if _db_manager is None:
        _db_manager = DatabaseManager()
    return _db_manager


def get_agent_factory_service() -> DebateAgentFactory:
    global _agent_factory
    if _agent_factory is None:
        _agent_factory = DebateAgentFactory(
            get_neo4j_connector_service(), query_proxy=get_graph_query_proxy_service()
        )
    return _agent_factory


def get_semantic_flow_factory_service() -> SemanticFlowAgentFactory:
    global _semantic_flow_factory
    if _semantic_flow_factory is None:
        _semantic_flow_factory = SemanticFlowAgentFactory.with_semantic_flow(
            get_neo4j_connector_service(),
        )
    return _semantic_flow_factory


def get_vector_store_service():
    global _vector_store
    if _vector_store is None:
        from extraction.vector_store import VectorStore

        _vector_store = VectorStore(api_key=os.getenv("OPENAI_API_KEY", ""))
    return _vector_store


def get_semantic_agent_flow_service() -> SemanticAgentFlow:
    global _semantic_agent_flow
    if _semantic_agent_flow is None:
        graph_targets = graph_registry.list_graphs()
        default_database = (
            str(getattr(graph_targets[0], "database", "") or "neo4j")
            if graph_targets
            else "neo4j"
        )
        _semantic_agent_flow = get_semantic_flow_factory_service().create(
            SemanticFlowAgentConfig(
                mode="semantic",
                workspace_id="runtime",
                database=default_database,
                ontology_profile="default",
                graph_targets=graph_targets,
            )
        )
    return _semantic_agent_flow


def get_graph_query_proxy_service() -> QueryProxy:
    global _graph_query_proxy
    if _graph_query_proxy is None:
        _graph_query_proxy = QueryProxy(get_neo4j_connector_service())
    return _graph_query_proxy


def get_fulltext_index_manager_service() -> FulltextIndexManager:
    global _fulltext_index_manager
    if _fulltext_index_manager is None:
        _fulltext_index_manager = FulltextIndexManager(get_neo4j_connector_service())
    return _fulltext_index_manager


def get_platform_session_store_service() -> PlatformSessionStore:
    global _platform_session_store
    if _platform_session_store is None:
        _platform_session_store = PlatformSessionStore()
    return _platform_session_store


def get_backend_specialist_agent_service() -> BackendSpecialistAgent:
    global _backend_specialist_agent
    if _backend_specialist_agent is None:
        _backend_specialist_agent = BackendSpecialistAgent()
    return _backend_specialist_agent


def get_frontend_specialist_agent_service() -> FrontendSpecialistAgent:
    global _frontend_specialist_agent
    if _frontend_specialist_agent is None:
        _frontend_specialist_agent = FrontendSpecialistAgent()
    return _frontend_specialist_agent


def get_runtime_raw_ingestor() -> RuntimeRawIngestor:
    global _runtime_raw_ingestor
    if _runtime_raw_ingestor is None:
        _runtime_raw_ingestor = RuntimeRawIngestor(db_manager=get_db_manager_service())
    return _runtime_raw_ingestor


def get_memory_service() -> GraphMemoryService:
    global _memory_service
    if _memory_service is None:
        _memory_service = GraphMemoryService(
            db_manager=get_db_manager_service(),
            runtime_raw_ingestor=get_runtime_raw_ingestor(),
            semantic_agent_flow=get_semantic_agent_flow_service(),
            query_proxy=get_graph_query_proxy_service(),
        )
    return _memory_service


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def batch_status_file_path() -> str:
    return os.getenv("SEOCHO_BATCH_STATUS_FILE", "/tmp/seocho_batch_status")


def invalidate_semantic_vocabulary_cache() -> None:
    try:
        get_semantic_agent_flow_service().resolver.vocabulary_resolver.clear_cache()
    except Exception:
        logger.debug("Semantic vocabulary cache invalidation skipped.", exc_info=True)


def get_databases_impl() -> str:
    dbs = db_registry.list_databases()
    graphs = graph_registry.list_graph_ids()
    return f"Available Graphs: {graphs}; Databases: {dbs}"


def get_graphs_impl() -> str:
    return json.dumps([target.to_public_dict() for target in graph_registry.list_graphs()])


def get_schema_impl(database: str = "neo4j", *, graph_id: Optional[str] = None) -> str:
    if not db_registry.is_valid(database):
        return f"Error: Unknown database '{database}'. Valid: {db_registry.list_databases()}"
    connector = get_neo4j_connector_service()
    if graph_id is not None:
        return connector.get_schema(database, graph_id=graph_id)
    return connector.get_schema(database)
