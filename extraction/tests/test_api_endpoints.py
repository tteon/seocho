"""Tests for API endpoints."""

import importlib
import os
import sys
import types
import copy
from contextlib import contextmanager, nullcontext
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

ROOT_DIR = os.path.join(os.path.dirname(__file__), "..", "..")
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)


@pytest.fixture(scope="module")
def app_module():
    """Import agent_server with heavy runtime dependencies mocked."""
    mock_graph_db = MagicMock()
    mock_graph_db.driver.return_value = MagicMock()
    fake_neo4j = types.ModuleType("neo4j")
    fake_neo4j.GraphDatabase = mock_graph_db
    fake_neo4j_exceptions = types.ModuleType("neo4j.exceptions")
    fake_neo4j_exceptions.ServiceUnavailable = RuntimeError
    fake_neo4j_exceptions.SessionExpired = RuntimeError
    fake_faiss = MagicMock()
    fake_openai = types.ModuleType("openai")
    fake_openai.OpenAI = MagicMock()
    
    class DummyAgent:
        def __init__(self, *args, **kwargs):
            self.name = kwargs.get("name", "DummyAgent")
            self.instructions = kwargs.get("instructions", "")
            self.tools = kwargs.get("tools", [])
            self.handoffs = kwargs.get("handoffs", [])

    class DummyRunner:
        @staticmethod
        async def run(*args, **kwargs):
            return types.SimpleNamespace(final_output="", to_input_list=lambda: [])

    def function_tool(func):
        return func

    class DummyRunContextWrapper:
        pass

    fake_agents = types.SimpleNamespace(
        Agent=DummyAgent,
        Runner=DummyRunner,
        function_tool=function_tool,
        RunContextWrapper=DummyRunContextWrapper,
        trace=lambda *args, **kwargs: nullcontext(),
    )

    with patch.dict(
        os.environ,
        {
            "OPENAI_API_KEY": "test-key",
            "NEO4J_URI": "bolt://localhost:7687",
            "NEO4J_USER": "neo4j",
            "NEO4J_PASSWORD": "password",
        },
        clear=False,
    ):
        with patch.dict(
            sys.modules,
            {
                "neo4j": fake_neo4j,
                "neo4j.exceptions": fake_neo4j_exceptions,
                "faiss": fake_faiss,
                "openai": fake_openai,
                "agents": fake_agents,
            },
        ):
            import runtime.agent_server as agent_server

            return importlib.reload(agent_server)


@pytest.fixture
async def client(app_module):
    transport = httpx.ASGITransport(app=app_module.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as test_client:
        yield test_client


@pytest.mark.anyio
class TestListEndpoints:
    """Test endpoints without external DB/runtime dependencies."""

    async def test_runtime_agent_server_aliases_flat_import(self, app_module):
        import runtime.agent_server as runtime_agent_server

        assert app_module.__name__ == "runtime.agent_server"
        assert runtime_agent_server.__name__ == "runtime.agent_server"
        assert app_module.__file__ == runtime_agent_server.__file__

    async def test_list_databases(self, client):
        response = await client.get("/databases")
        assert response.status_code == 200
        data = response.json()
        assert "databases" in data
        assert isinstance(data["databases"], list)

    async def test_list_graphs(self, client):
        response = await client.get("/graphs")
        assert response.status_code == 200
        data = response.json()
        assert "graphs" in data
        assert isinstance(data["graphs"], list)

    async def test_list_agents(self, client):
        response = await client.get("/agents")
        assert response.status_code == 200
        data = response.json()
        assert "agents" in data

    # --- authz gate on list endpoints (PR cluster fix, 3f5b394) ---
    # These pin the require_runtime_permission wiring added to the three
    # infra-listing GET endpoints. Without the gate the endpoint returns
    # 200 regardless, so patching the permission check to raise and
    # asserting 403 fails on the unguarded code.

    async def test_list_databases_denied_returns_403(self, client, app_module):
        with patch.object(
            app_module, "require_runtime_permission",
            side_effect=PermissionError("role 'user' not allowed for action 'read_databases'"),
        ):
            response = await client.get("/databases")
        assert response.status_code == 403

    async def test_list_graphs_denied_returns_403(self, client, app_module):
        with patch.object(
            app_module, "require_runtime_permission",
            side_effect=PermissionError("denied"),
        ):
            response = await client.get("/graphs")
        assert response.status_code == 403

    async def test_list_agents_denied_returns_403(self, client, app_module):
        with patch.object(
            app_module, "require_runtime_permission",
            side_effect=PermissionError("denied"),
        ):
            response = await client.get("/agents")
        assert response.status_code == 403

    async def test_list_databases_passes_workspace_id_to_authz(self, client, app_module):
        with patch.object(app_module, "require_runtime_permission") as mock_perm:
            response = await client.get("/databases", params={"workspace_id": "tenant_a"})
        assert response.status_code == 200
        _, kwargs = mock_perm.call_args
        assert kwargs["workspace_id"] == "tenant_a"
        assert kwargs["action"] == "read_databases"

    # --- IDOR fix: platform chat session GET/DELETE were unguarded ---
    # Any caller could read or clear any session_id. These pin the authz gate.

    async def test_chat_session_get_denied_returns_403(self, client, app_module):
        with patch.object(
            app_module, "require_runtime_permission", side_effect=PermissionError("denied"),
        ):
            response = await client.get("/platform/chat/session/sess-1")
        assert response.status_code == 403

    async def test_chat_session_delete_denied_returns_403(self, client, app_module):
        with patch.object(
            app_module, "require_runtime_permission", side_effect=PermissionError("denied"),
        ):
            response = await client.delete("/platform/chat/session/sess-1")
        assert response.status_code == 403

    async def test_chat_session_get_allowed_by_default(self, client, app_module):
        # auth disabled -> require_runtime_permission is a no-op -> 200 (preserved)
        response = await client.get("/platform/chat/session/unknown-sess")
        assert response.status_code == 200
        assert response.json()["history"] == []

    async def test_chat_session_authz_uses_session_workspace(self, client, app_module):
        app_module.platform_session_store.append(
            "sess-b", "user", "hi", metadata={"workspace_id": "tenant_b"}
        )
        with patch.object(app_module, "require_runtime_permission") as mock_perm:
            response = await client.get("/platform/chat/session/sess-b")
        assert response.status_code == 200
        _, kwargs = mock_perm.call_args
        assert kwargs["workspace_id"] == "tenant_b"
        assert kwargs["action"] == "run_platform"

    async def test_execute_cypher_tool_uses_query_proxy(self, app_module):
        context = types.SimpleNamespace(
            context=app_module.ServerContext(
                user_id="u1",
                workspace_id="default",
                allowed_databases=["kgnormal"],
            )
        )
        fake_proxy = types.SimpleNamespace(
            query=MagicMock(return_value=[{"ok": 1}]),
        )
        with patch.object(app_module, "query_proxy", fake_proxy), patch.object(
            app_module.graph_registry,
            "find_by_database",
            return_value=types.SimpleNamespace(vocabulary_profile="finance"),
        ):
            raw = app_module.execute_cypher_tool(
                context,
                "MATCH (n) RETURN n LIMIT 1",
                database="kgnormal",
            )

        assert raw == '[{"ok": 1}]'
        request = fake_proxy.query.call_args.args[0]
        assert request.workspace_id == "default"
        assert request.database == "kgnormal"
        assert request.ontology_profile == "finance"

    async def test_runtime_health_endpoint(self, client):
        response = await client.get("/health/runtime")
        assert response.status_code == 200
        payload = response.json()
        assert payload["scope"] == "runtime"
        assert "components" in payload

    async def test_batch_health_endpoint(self, client):
        response = await client.get("/health/batch")
        assert response.status_code == 200
        payload = response.json()
        assert payload["scope"] == "batch"
        assert payload["status"] in {"ready", "degraded", "blocked"}

    async def test_run_agent_semantic_endpoint(self, client, app_module):
        with patch.object(app_module.semantic_agent_flow, "run") as mock_run:
            mock_run.return_value = {
                "response": "Route selected: LPG.",
                "trace_steps": [],
                "route": "lpg",
                "semantic_context": {"entities": ["Neo4j"], "matches": {}, "unresolved_entities": []},
                "lpg_result": {"mode": "lpg", "summary": "", "records": []},
                "rdf_result": None,
            }
            response = await client.post(
                "/run_agent_semantic",
                json={"query": "Tell me about Neo4j", "workspace_id": "default"},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["route"] == "lpg"
            _, kwargs = mock_run.call_args
            assert kwargs["workspace_id"] == "default"
            assert kwargs["reasoning_mode"] is False
            assert kwargs["repair_budget"] == 0

    async def test_run_agent_semantic_with_overrides(self, client, app_module):
        with patch.object(app_module.semantic_agent_flow, "run") as mock_run:
            mock_run.return_value = {
                "response": "Route selected: LPG.",
                "trace_steps": [],
                "route": "lpg",
                "semantic_context": {
                    "entities": ["Neo4j"],
                    "matches": {"Neo4j": [{"source": "override"}]},
                    "unresolved_entities": [],
                    "overrides_applied": {"Neo4j": {"database": "kgnormal", "node_id": 1}},
                },
                "lpg_result": {"mode": "lpg", "summary": "", "records": []},
                "rdf_result": None,
            }
            response = await client.post(
                "/run_agent_semantic",
                json={
                    "query": "Tell me about Neo4j",
                    "workspace_id": "default",
                    "databases": ["kgnormal"],
                    "entity_overrides": [
                        {"question_entity": "Neo4j", "database": "kgnormal", "node_id": 1}
                    ],
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert "overrides_applied" in payload["semantic_context"]
            _, kwargs = mock_run.call_args
            assert kwargs["workspace_id"] == "default"

    async def test_run_agent_semantic_endpoint_passes_reasoning_mode(self, client, app_module):
        with patch.object(app_module.semantic_agent_flow, "run") as mock_run, patch.object(
            app_module.memory_service,
            "ontology_context_mismatch",
            return_value={"mismatch": False, "databases": []},
        ):
            mock_run.return_value = {
                "response": "Route selected: LPG.",
                "trace_steps": [],
                "route": "lpg",
                "query_mode": "graph_cot",
                "graph_cot": {
                    "guardrail_verdict": {"decision": "pass"},
                    "final_answer": {"status": "answered"},
                },
                "semantic_context": {
                    "entities": ["Neo4j"],
                    "matches": {},
                    "unresolved_entities": [],
                    "reasoning": {"requested": True, "attempt_count": 2, "terminal_reason": "sufficient"},
                },
                "lpg_result": {"mode": "lpg", "summary": "", "records": []},
                "rdf_result": None,
            }
            response = await client.post(
                "/run_agent_semantic",
                json={
                    "query": "Tell me about Neo4j",
                    "workspace_id": "default",
                    "reasoning_mode": True,
                    "repair_budget": 2,
                    "query_mode": "graph_cot",
                    "reasoning_cycle": {
                        "enabled": True,
                        "anomaly_sources": ["unsupported_answer"],
                    },
                },
            )
            assert response.status_code == 200
            assert response.json()["query_mode"] == "graph_cot"
            assert response.json()["graph_cot"]["guardrail_verdict"]["decision"] == "pass"
            _, kwargs = mock_run.call_args
            assert kwargs["reasoning_mode"] is True
            assert kwargs["repair_budget"] == 2
            assert kwargs["query_mode"] == "graph_cot"
            assert kwargs["reasoning_cycle"]["enabled"] is True
            assert "ontology_context_mismatch" in kwargs

    async def test_run_agent_semantic_endpoint_returns_support_and_strategy_metadata(self, client, app_module):
        with patch.object(app_module.semantic_agent_flow, "run") as mock_run, patch.object(
            app_module.memory_service,
            "ontology_context_mismatch",
        ) as mock_context:
            mock_run.return_value = {
                "response": "Route selected: LPG.",
                "trace_steps": [],
                "route": "lpg",
                "semantic_context": {"entities": ["Neo4j"]},
                "lpg_result": {"records": [{"target_entity": "Cypher"}]},
                "rdf_result": None,
                "support_assessment": {"status": "supported", "reason": "sufficient"},
                "strategy_decision": {"executed_mode": "semantic_direct"},
                "run_metadata": {"run_id": "run_123", "recorded": True},
                "evidence_bundle": {"intent_id": "relationship_lookup", "grounded_slots": ["target_entity"]},
                "reasoning_cycle": {"enabled": True, "status": "clean", "observed_anomalies": []},
            }
            mock_context.return_value = {
                "mismatch": False,
                "missing_context": False,
                "databases": [],
                "warning": "",
            }
            response = await client.post(
                "/run_agent_semantic",
                json={"query": "Tell me about Neo4j", "workspace_id": "default"},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["support_assessment"]["status"] == "supported"
            assert payload["strategy_decision"]["executed_mode"] == "semantic_direct"
            assert payload["run_metadata"]["run_id"] == "run_123"
            assert payload["reasoning_cycle"]["status"] == "clean"
            assert payload["ontology_context_mismatch"]["mismatch"] is False
            assert payload["semantic_context"]["ontology_context_mismatch"]["mismatch"] is False

    async def test_semantic_runs_list_endpoint(self, client, app_module):
        with patch.object(app_module, "list_semantic_runs") as mock_list:
            mock_list.return_value = [
                {
                    "run_id": "run_123",
                    "workspace_id": "default",
                    "timestamp": "2026-04-11T10:00:00Z",
                    "route": "lpg",
                    "intent_id": "relationship_lookup",
                    "query_preview": "What is Neo4j connected to?",
                    "support_status": "supported",
                    "support_reason": "sufficient",
                    "support_coverage": 1.0,
                    "lpg_record_count": 1,
                    "rdf_record_count": 0,
                    "response_preview": "Neo4j uses Cypher.",
                }
            ]
            response = await client.get("/semantic/runs", params={"workspace_id": "default", "route": "lpg"})
            assert response.status_code == 200
            payload = response.json()
            assert payload["runs"][0]["run_id"] == "run_123"
            _, kwargs = mock_list.call_args
            assert kwargs["workspace_id"] == "default"
            assert kwargs["route"] == "lpg"

    async def test_semantic_run_get_endpoint(self, client, app_module):
        with patch.object(app_module, "get_semantic_run") as mock_get:
            mock_get.return_value = {
                "run_id": "run_123",
                "workspace_id": "default",
                "timestamp": "2026-04-11T10:00:00Z",
                "route": "lpg",
                "intent_id": "relationship_lookup",
                "query_preview": "What is Neo4j connected to?",
                "support_status": "supported",
                "support_reason": "sufficient",
                "support_coverage": 1.0,
                "support_assessment": {"status": "supported"},
                "strategy_decision": {"executed_mode": "semantic_direct"},
                "reasoning": {"requested": False},
                "evidence_summary": {"grounded_slots": ["target_entity"]},
                "lpg_record_count": 1,
                "rdf_record_count": 0,
                "response_preview": "Neo4j uses Cypher.",
            }
            response = await client.get("/semantic/runs/run_123", params={"workspace_id": "default"})
            assert response.status_code == 200
            payload = response.json()
            assert payload["run_id"] == "run_123"
            _, kwargs = mock_get.call_args
            assert kwargs["workspace_id"] == "default"
            assert kwargs["run_id"] == "run_123"

    async def test_fulltext_ensure_endpoint(self, client, app_module):
        with patch.object(app_module, "ensure_fulltext_indexes_impl") as mock_impl:
            mock_impl.return_value = {
                "results": [
                    {
                        "database": "kgnormal",
                        "index_name": "entity_fulltext",
                        "exists": True,
                        "created": False,
                        "state": "ONLINE",
                        "labels": ["Entity"],
                        "properties": ["name"],
                        "message": "Index already exists.",
                    }
                ]
            }
            response = await client.post(
                "/indexes/fulltext/ensure",
                json={"workspace_id": "default", "databases": ["kgnormal"]},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["results"][0]["database"] == "kgnormal"

    async def test_rules_assess_endpoint(self, client, app_module):
        with patch.object(app_module, "assess_rule_profile") as mock_assess:
            mock_assess.return_value = {
                "workspace_id": "default",
                "rule_profile": {"schema_version": "rules.v1", "rules": []},
                "shacl_like": {"schema_version": "rules.v1", "shapes": []},
                "validation_summary": {"total_nodes": 2, "passed_nodes": 2, "failed_nodes": 0},
                "violation_breakdown": [],
                "export_preview": {"schema_version": "rules.v1", "statements": [], "unsupported_rules": []},
                "practical_readiness": {
                    "status": "ready",
                    "score": 1.0,
                    "pass_ratio": 1.0,
                    "enforceable_ratio": 1.0,
                    "failed_nodes": 0,
                    "total_nodes": 2,
                    "total_rules": 0,
                    "unsupported_rules": 0,
                    "recommendations": ["You can apply exported Cypher constraints and keep /rules/validate in ingestion CI."],
                    "top_violations": [],
                },
            }
            response = await client.post(
                "/rules/assess",
                json={"workspace_id": "default", "graph": {"nodes": [], "relationships": []}},
            )
            assert response.status_code == 200
            data = response.json()
            assert data["practical_readiness"]["status"] == "ready"

    async def test_rules_export_shacl_endpoint(self, client, app_module):
        with patch.object(app_module, "export_rule_profile_to_shacl") as mock_export:
            mock_export.return_value = {
                "workspace_id": "default",
                "schema_version": "rules.v1",
                "shapes": [{"shape_id": "CompanyShape", "target_class": "Company", "properties": []}],
                "turtle": "@prefix sh: <http://www.w3.org/ns/shacl#> .\n",
                "unsupported_rules": [],
            }
            response = await client.post(
                "/rules/export/shacl",
                json={"workspace_id": "default", "rule_profile": {"schema_version": "rules.v1", "rules": []}},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["schema_version"] == "rules.v1"
            assert isinstance(payload["shapes"], list)

    async def test_semantic_artifact_draft_create_endpoint(self, client, app_module):
        with patch.object(app_module, "create_semantic_artifact_draft") as mock_create:
            mock_create.return_value = {
                "workspace_id": "default",
                "artifact_id": "sa_1",
                "name": "draft1",
                "status": "draft",
                "created_at": "2026-01-01T00:00:00Z",
                "approved_at": None,
                "approved_by": None,
                "approval_note": None,
                "source_summary": {},
                "ontology_candidate": {"ontology_name": "x", "classes": [], "relationships": []},
                "shacl_candidate": {"shapes": []},
            }
            response = await client.post(
                "/semantic/artifacts/drafts",
                json={
                    "workspace_id": "default",
                    "name": "draft1",
                    "ontology_candidate": {"ontology_name": "x", "classes": [], "relationships": []},
                    "shacl_candidate": {"shapes": []},
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "draft"

    async def test_semantic_artifact_approve_endpoint(self, client, app_module):
        with patch.object(app_module, "approve_semantic_artifact_draft") as mock_approve:
            mock_approve.return_value = {
                "workspace_id": "default",
                "artifact_id": "sa_1",
                "name": "draft1",
                "status": "approved",
                "created_at": "2026-01-01T00:00:00Z",
                "approved_at": "2026-01-01T01:00:00Z",
                "approved_by": "reviewer",
                "approval_note": "ok",
                "source_summary": {},
                "ontology_candidate": {"ontology_name": "x", "classes": [], "relationships": []},
                "shacl_candidate": {"shapes": []},
            }
            response = await client.post(
                "/semantic/artifacts/sa_1/approve",
                json={
                    "workspace_id": "default",
                    "approved_by": "reviewer",
                    "approval_note": "ok",
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "approved"

    async def test_semantic_artifact_deprecate_endpoint(self, client, app_module):
        with patch.object(app_module, "deprecate_semantic_artifact_approved") as mock_deprecate:
            mock_deprecate.return_value = {
                "workspace_id": "default",
                "artifact_id": "sa_1",
                "name": "draft1",
                "status": "deprecated",
                "created_at": "2026-01-01T00:00:00Z",
                "approved_at": "2026-01-01T01:00:00Z",
                "approved_by": "reviewer",
                "approval_note": "ok",
                "deprecated_at": "2026-01-01T02:00:00Z",
                "deprecated_by": "reviewer",
                "deprecation_note": "superseded",
                "source_summary": {},
                "ontology_candidate": {"ontology_name": "x", "classes": [], "relationships": []},
                "shacl_candidate": {"shapes": []},
                "vocabulary_candidate": {"schema_version": "vocabulary.v2", "profile": "skos", "terms": []},
            }
            response = await client.post(
                "/semantic/artifacts/sa_1/deprecate",
                json={
                    "workspace_id": "default",
                    "deprecated_by": "reviewer",
                    "deprecation_note": "superseded",
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "deprecated"

    async def test_semantic_artifact_list_endpoint(self, client, app_module):
        with patch.object(app_module, "read_semantic_artifacts") as mock_list:
            mock_list.return_value = {
                "workspace_id": "default",
                "artifacts": [{"artifact_id": "sa_1", "status": "draft"}],
            }
            response = await client.get("/semantic/artifacts?workspace_id=default&status=draft")
            assert response.status_code == 200
            payload = response.json()
            assert payload["artifacts"][0]["artifact_id"] == "sa_1"

    async def test_semantic_artifact_get_endpoint(self, client, app_module):
        with patch.object(app_module, "read_semantic_artifact") as mock_get:
            mock_get.return_value = {
                "workspace_id": "default",
                "artifact_id": "sa_1",
                "name": "draft1",
                "status": "draft",
                "created_at": "2026-01-01T00:00:00Z",
                "approved_at": None,
                "approved_by": None,
                "approval_note": None,
                "source_summary": {},
                "ontology_candidate": {"ontology_name": "x", "classes": [], "relationships": []},
                "shacl_candidate": {"shapes": []},
            }
            response = await client.get("/semantic/artifacts/sa_1?workspace_id=default")
            assert response.status_code == 200
            payload = response.json()
            assert payload["artifact_id"] == "sa_1"

    async def test_platform_chat_send_endpoint(self, client, app_module):
        with patch.object(app_module.backend_specialist_agent, "execute", new_callable=AsyncMock) as mock_execute:
            with patch.object(app_module.frontend_specialist_agent, "build_ui_payload") as mock_ui:
                mock_execute.return_value = {
                    "response": "platform response",
                    "trace_steps": [{"type": "GENERATION", "agent": "A", "content": "x", "metadata": {}}],
                    "ontology_context_mismatch": {"mismatch": False, "databases": []},
                }
                mock_ui.return_value = {"cards": [], "trace_summary": {}, "entity_candidates": []}
                response = await client.post(
                    "/platform/chat/send",
                    json={
                        "session_id": "s1",
                        "message": "hello",
                        "mode": "semantic",
                        "workspace_id": "default",
                        "reasoning_cycle": {"enabled": True, "anomaly_sources": ["unsupported_answer"]},
                    },
                )
                assert response.status_code == 200
                data = response.json()
                assert data["session_id"] == "s1"
                assert data["assistant_message"] == "platform response"
                assert data["ontology_context_mismatch"]["mismatch"] is False
                _, kwargs = mock_execute.call_args
                assert kwargs["request_payload"]["reasoning_cycle"]["enabled"] is True

    async def test_run_agent_scopes_graph_ids_and_returns_ontology_context(self, client, app_module):
        class _FakeSemanticFlow:
            def run(self, *, question, databases, entity_overrides, workspace_id, reasoning_mode, repair_budget):
                assert question == "hello"
                assert databases == ["kgnormal"]
                assert entity_overrides == {}
                assert workspace_id == "default"
                assert reasoning_mode is False
                assert repair_budget == 0
                return {
                    "response": "semantic response",
                    "trace_steps": [
                        {
                            "id": "0",
                            "type": "GENERATION",
                            "agent": "AnswerGenerationAgent",
                            "content": "semantic response",
                            "metadata": {},
                        }
                    ],
                }

        mismatch = {"mismatch": False, "databases": [{"database": "kgnormal"}]}
        target = types.SimpleNamespace(database="kgnormal")
        with patch.object(app_module.graph_registry, "list_graph_ids", return_value=["kgnormal"]):
            with patch.object(app_module.graph_registry, "is_valid_graph", return_value=True):
                with patch.object(app_module.graph_registry, "get_graph", return_value=target):
                    with patch.object(app_module, "semantic_agent_flow", _FakeSemanticFlow()):
                        with patch.object(app_module.memory_service, "ontology_context_mismatch", return_value=mismatch):
                            response = await client.post(
                                "/run_agent",
                                json={
                                    "query": "hello",
                                    "workspace_id": "default",
                                    "user_id": "u1",
                                    "graph_ids": ["kgnormal"],
                                },
                            )
        assert response.status_code == 200
        payload = response.json()
        assert payload["response"] == "semantic response"
        assert payload["ontology_context_mismatch"] == mismatch
        assert payload["trace_steps"][0]["type"] == "ROUTING_POLICY"
        assert payload["trace_steps"][-1]["type"] == "METRIC"
        assert payload["trace_steps"][-1]["metadata"]["usage"]["source"] == "estimated_char_count"

    async def test_run_agent_can_force_agentic_router_with_runtime_budgets(self, client, app_module):
        class _FakeRuntime:
            def __init__(self):
                self.calls = []

            @contextmanager
            def trace(self, _name):
                yield

            async def run(self, *, agent, input, context, max_turns=None):
                self.calls.append(
                    {
                        "agent": agent,
                        "input": input,
                        "context": context,
                        "max_turns": max_turns,
                    }
                )
                return types.SimpleNamespace(
                    final_output="router response",
                    chat_history=[],
                    messages=[],
                )

        fake_runtime = _FakeRuntime()
        mismatch = {"mismatch": False, "databases": [{"database": "kgnormal"}]}
        target = types.SimpleNamespace(database="kgnormal")
        with patch.object(app_module.graph_registry, "list_graph_ids", return_value=["kgnormal"]):
            with patch.object(app_module.graph_registry, "is_valid_graph", return_value=True):
                with patch.object(app_module.graph_registry, "get_graph", return_value=target):
                    with patch.object(app_module, "get_agents_runtime", return_value=fake_runtime):
                        with patch.object(app_module.memory_service, "ontology_context_mismatch", return_value=mismatch):
                            response = await client.post(
                                "/run_agent",
                                json={
                                    "query": "hello",
                                    "workspace_id": "default",
                                    "user_id": "u1",
                                    "graph_ids": ["kgnormal"],
                                    "prefer_agentic_tools": True,
                                    "max_steps": 7,
                                    "tool_budget": 2,
                                },
                            )

        assert response.status_code == 200
        payload = response.json()
        assert payload["response"] == "router response"
        assert len(fake_runtime.calls) == 1
        runtime_call = fake_runtime.calls[0]
        assert runtime_call["input"] == "hello"
        assert runtime_call["max_turns"] == 7
        assert runtime_call["context"].allowed_databases == ["kgnormal"]
        assert runtime_call["context"].max_turns == 7
        assert runtime_call["context"].tool_budget == 2

    async def test_run_debate_returns_blocked_state_when_no_ready_agents(self, client, app_module):
        with patch.object(app_module.graph_registry, "list_graph_ids", return_value=["kgnormal"]):
            with patch.object(app_module.graph_registry, "is_valid_graph", return_value=True):
                with patch.object(app_module.graph_registry, "get_graph", return_value=types.SimpleNamespace(database="kgnormal")):
                    with patch.object(app_module.memory_service, "ontology_context_mismatch", return_value={"mismatch": False, "databases": []}):
                        with patch.object(app_module.agent_factory, "create_agents_for_graphs") as mock_create:
                            with patch.object(app_module.agent_factory, "get_agents_for_graphs") as mock_get_agents:
                                mock_create.return_value = [
                                    {
                                        "graph": "kgnormal",
                                        "database": "kgnormal",
                                        "status": "degraded",
                                        "reason": "Graph not found",
                                    }
                                ]
                                mock_get_agents.return_value = {}
                                response = await client.post(
                                    "/run_debate",
                                    json={
                                        "query": "compare entities",
                                        "workspace_id": "default",
                                        "user_id": "u1",
                                        "graph_ids": ["kgnormal"],
                                    },
                                )
                                assert response.status_code == 200
                                payload = response.json()
                                assert payload["debate_state"] == "blocked"
                                assert payload["degraded"] is True
                                assert payload["debate_results"] == []
                                assert payload["ontology_context_mismatch"]["mismatch"] is False

    async def test_run_debate_rejects_invalid_graph(self, client, app_module):
        with patch.object(app_module.graph_registry, "list_graph_ids", return_value=["kgnormal"]):
            with patch.object(app_module.graph_registry, "is_valid_graph", return_value=False):
                response = await client.post(
                    "/run_debate",
                    json={
                        "query": "compare entities",
                        "workspace_id": "default",
                        "user_id": "u1",
                        "graph_ids": ["missing"],
                    },
                )
                assert response.status_code == 400
                assert "Invalid graph" in response.text

    async def test_run_debate_accepts_registered_database_without_explicit_graph_alias(self, client, app_module):
        graph_id = "finderrt20260417d"
        target = types.SimpleNamespace(graph_id=graph_id, database=graph_id)

        class _FakeDebateOrchestrator:
            def __init__(self, *, agents, supervisor, shared_memory):
                assert list(agents.keys()) == [graph_id]

            async def run_debate(self, query, context):
                assert query == "compare entities"
                assert context.allowed_databases == [graph_id]
                assert context.max_turns == 9
                assert context.tool_budget == 3
                assert context.reasoning_cycle["enabled"] is True
                return {
                    "response": "semantic debate response",
                    "trace_steps": [],
                    "debate_results": [
                        {
                            "agent": "Agent_finderrt20260417d",
                            "graph": graph_id,
                            "db": graph_id,
                            "response": "semantic debate response",
                        }
                    ],
                    "reasoning_cycle": {
                        "enabled": True,
                        "status": "anomaly_detected",
                        "observed_anomalies": [{"source": "unsupported_answer"}],
                    },
                }

        with patch.object(app_module.graph_registry, "list_graph_ids", return_value=["kgnormal"]):
            with patch.object(app_module.graph_registry, "is_valid_graph", return_value=False):
                with patch.object(app_module.db_registry, "is_valid", side_effect=lambda value: value == graph_id):
                    with patch.object(app_module.graph_registry, "find_by_database", return_value=None):
                        with patch.object(app_module.graph_registry, "ensure_default_graph", return_value=target) as mock_ensure:
                            with patch.object(app_module.memory_service, "ontology_context_mismatch", return_value={"mismatch": False, "databases": [{"database": graph_id}]}):
                                with patch.object(app_module.agent_factory, "create_agents_for_graphs") as mock_create:
                                    with patch.object(app_module.agent_factory, "get_agents_for_graphs") as mock_get:
                                        with patch.object(app_module, "DebateOrchestrator", _FakeDebateOrchestrator):
                                            mock_create.return_value = [
                                                {
                                                    "graph": graph_id,
                                                    "database": graph_id,
                                                    "status": "ready",
                                                    "reason": "created",
                                                }
                                            ]
                                            mock_get.return_value = {
                                                graph_id: types.SimpleNamespace(
                                                    name="Agent_finderrt20260417d",
                                                    graph_database=graph_id,
                                                )
                                            }
                                            response = await client.post(
                                                "/run_debate",
                                                json={
                                                    "query": "compare entities",
                                                    "workspace_id": "default",
                                                    "user_id": "u1",
                                                    "graph_ids": [graph_id],
                                                    "max_steps": 9,
                                                    "tool_budget": 3,
                                                    "reasoning_cycle": {"enabled": True},
                                                },
                                            )

        assert response.status_code == 200
        payload = response.json()
        assert payload["response"] == "semantic debate response"
        assert payload["debate_state"] == "ready"
        assert payload["reasoning_cycle"]["status"] == "anomaly_detected"
        mock_ensure.assert_called_once_with(graph_id)
        mock_create.assert_called_once()
        assert mock_create.call_args.args[0] == [graph_id]
        assert mock_get.call_args.args[0] == [graph_id]

    async def test_platform_raw_ingest_endpoint(self, client, app_module):
        mock_ingestor = MagicMock()
        with patch.object(app_module, "get_runtime_raw_ingestor", return_value=mock_ingestor):
            mock_ingest = mock_ingestor.ingest_records
            mock_ingest.return_value = {
                "target_database": "kgnormal",
                "records_received": 2,
                "records_processed": 2,
                "records_failed": 0,
                "total_nodes": 5,
                "total_relationships": 3,
                "status": "success",
                "errors": [],
            }
            response = await client.post(
                "/platform/ingest/raw",
                json={
                    "workspace_id": "default",
                    "target_database": "kgnormal",
                    "records": [
                        {"id": "r1", "content": "Alpha acquires Beta."},
                        {"id": "r2", "content": "Beta serves Alpha."},
                    ],
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "success"
            assert payload["ok"] is True
            assert payload["domain_error"] == ""
            assert payload["records_processed"] == 2

    async def test_platform_raw_ingest_endpoint_rejects_noncanonical_database_names(self, client, app_module):
        mock_ingestor = MagicMock()
        with patch.object(app_module, "get_runtime_raw_ingestor", return_value=mock_ingestor):
            response = await client.post(
                "/platform/ingest/raw",
                json={
                    "workspace_id": "default",
                    "target_database": "FinderRuntimeContainer20260418",
                    "records": [
                        {"id": "r1", "content": "Alpha acquires Beta."},
                    ],
                },
            )

            assert response.status_code == 422
            payload = response.json()
            assert payload["detail"][0]["loc"] == ["body", "target_database"]
            mock_ingestor.ingest_records.assert_not_called()

    async def test_platform_raw_ingest_endpoint_surfaces_rule_profile_and_fallback_metadata(self, client, app_module):
        mock_ingestor = MagicMock()
        with patch.object(app_module, "get_runtime_raw_ingestor", return_value=mock_ingestor):
            mock_ingestor.ingest_records.return_value = {
                "workspace_id": "default",
                "target_database": "kgnormal",
                "records_received": 1,
                "records_processed": 1,
                "records_failed": 0,
                "total_nodes": 3,
                "total_relationships": 2,
                "fallback_records": 1,
                "rule_profile": {"schema_version": "rules.v1", "rules": [{"label": "Company"}]},
                "semantic_artifacts": {
                    "ontology_candidate": {"ontology_name": "finder", "graph_model": "lpg"},
                    "shacl_candidate": {"shapes": []},
                    "vocabulary_candidate": {"profile": "skos", "terms": []},
                    "artifact_decision": {"status": "auto_applied"},
                },
                "status": "success_with_fallback",
                "warnings": [],
                "errors": [],
            }
            response = await client.post(
                "/platform/ingest/raw",
                json={
                    "workspace_id": "default",
                    "target_database": "kgnormal",
                    "records": [{"id": "r1", "content": "Alpha reports nested metrics."}],
                },
            )

            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "success_with_fallback"
            assert payload["fallback_records"] == 1
            assert payload["rule_profile"]["schema_version"] == "rules.v1"
            assert payload["semantic_artifacts"]["ontology_candidate"]["ontology_name"] == "finder"
            assert payload["semantic_artifacts"]["artifact_decision"]["status"] == "auto_applied"

    async def test_platform_raw_ingest_endpoint_exposes_domain_failure(self, client, app_module):
        mock_ingestor = MagicMock()
        with patch.object(app_module, "get_runtime_raw_ingestor", return_value=mock_ingestor):
            mock_ingestor.ingest_records.return_value = {
                "target_database": "kgnormal",
                "records_received": 1,
                "records_processed": 0,
                "records_failed": 1,
                "total_nodes": 0,
                "total_relationships": 0,
                "status": "failed",
                "errors": [
                    {
                        "record_id": "r1",
                        "error_type": "LoadError",
                        "message": "nested map property rejected",
                    }
                ],
                "warnings": [],
            }
            response = await client.post(
                "/platform/ingest/raw",
                json={
                    "workspace_id": "default",
                    "target_database": "kgnormal",
                    "records": [{"id": "r1", "content": "Alpha reports nested metrics."}],
                },
            )

            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "failed"
            assert payload["ok"] is False
            assert payload["domain_error"] == "status=failed, records_processed=0, records_failed=1"
            assert payload["records_processed"] == 0

    async def test_platform_raw_ingest_with_approved_artifact_id(self, client, app_module):
        mock_ingestor = MagicMock()
        with patch.object(app_module, "get_runtime_raw_ingestor", return_value=mock_ingestor):
            with patch.object(app_module, "resolve_approved_artifact_payload") as mock_resolve:
                mock_resolve.return_value = {
                    "ontology_candidate": {"ontology_name": "approved", "classes": [], "relationships": []},
                    "shacl_candidate": {"shapes": []},
                }
                mock_ingestor.ingest_records.return_value = {
                    "target_database": "kgnormal",
                    "records_received": 1,
                    "records_processed": 1,
                    "records_failed": 0,
                    "total_nodes": 3,
                    "total_relationships": 1,
                    "status": "success",
                    "errors": [],
                }
                response = await client.post(
                    "/platform/ingest/raw",
                    json={
                        "workspace_id": "default",
                        "target_database": "kgnormal",
                        "semantic_artifact_policy": "approved_only",
                        "approved_artifact_id": "sa_approved_1",
                        "records": [{"id": "r1", "content": "Alpha acquires Beta."}],
                    },
                )
                assert response.status_code == 200
                assert mock_resolve.call_count == 1
                args, kwargs = mock_ingestor.ingest_records.call_args
                assert kwargs["workspace_id"] == "default"
                assert kwargs["semantic_artifact_policy"] == "approved_only"
                assert kwargs["approved_artifacts"]["ontology_candidate"]["ontology_name"] == "approved"

    async def test_ontology_control_plane_profile_signal_select_and_evaluate(self, client, app_module, tmp_path):
        base_dir = tmp_path / "ontology_control_plane"
        with patch.dict(os.environ, {"ONTOLOGY_CONTROL_PLANE_DIR": str(base_dir)}):
            baseline = {
                "workspace_id": "default",
                "profile_id": "finance-core",
                "ontology_id": "finance",
                "version": "v1",
                "status": "approved",
                "ontology_candidate": {
                    "ontology_name": "finance",
                    "classes": [
                        {
                            "name": "FinancialMetric",
                            "aliases": ["metric"],
                            "properties": [{"name": "value", "aliases": ["revenue"]}],
                        }
                    ],
                    "relationships": [
                        {"type": "REPORTED", "aliases": ["reported revenue"]},
                    ],
                },
                "shacl_candidate": {
                    "shapes": [
                        {
                            "target_class": "FinancialMetric",
                            "properties": [{"path": "value", "constraint": "minCount"}],
                        }
                    ]
                },
                "route_hints": {"route_classes": ["R4_GRAPH_JOIN"]},
                "metrics": {"judge_score": 0.6, "slot_coverage": 0.8, "latency_ms": 1000, "token_cost": 500},
            }
            candidate = {
                **copy.deepcopy(baseline),
                "profile_id": "finance-core-v2",
                "status": "draft",
                "metrics": {"judge_score": 0.68, "slot_coverage": 0.9, "latency_ms": 900, "token_cost": 450},
            }
            candidate["ontology_candidate"]["classes"][0]["aliases"].append("DAS revenue")

            assert (await client.post("/semantic/ontology-profiles", json=baseline)).status_code == 200
            assert (await client.post("/semantic/ontology-profiles", json=candidate)).status_code == 200
            signal_response = await client.post(
                "/semantic/ontology-signals",
                json={
                    "workspace_id": "default",
                    "source": "indexing",
                    "kind": "alias_candidate",
                    "profile_id": "finance-core-v2",
                    "canonical": "FinancialMetric",
                    "observed": "revenue",
                    "confidence": 0.9,
                },
            )
            assert signal_response.status_code == 200
            assert signal_response.json()["signal_id"].startswith("os_")

            compiled = await client.get("/semantic/ontology-profiles/finance-core-v2/compiled")
            assert compiled.status_code == 200
            assert compiled.json()["label_aliases"]["revenue"] == "FinancialMetric"
            assert compiled.json()["required_slots"] == ["FinancialMetric.value"]

            selected = await client.post(
                "/semantic/ontology-profiles/select",
                json={
                    "workspace_id": "default",
                    "question": "Show DAS reported revenue",
                    "route_profile": {"route_class": "R4_GRAPH_JOIN"},
                    "include_drafts": True,
                },
            )
            assert selected.status_code == 200
            assert selected.json()["profile_id"] == "finance-core-v2"

            evaluated = await client.post(
                "/semantic/ontology-profiles/finance-core-v2/evaluate",
                json={"workspace_id": "default", "baseline_profile_id": "finance-core"},
            )
            assert evaluated.status_code == 200
            assert evaluated.json()["decision"] == "promote_candidate"
            assert evaluated.json()["expected_effect"]["quality_delta"] == 0.08

            promoted = await client.post(
                "/semantic/ontology-profiles/finance-core-v2/promote",
                json={"workspace_id": "default", "promoted_by": "reviewer"},
            )
            assert promoted.status_code == 200
            assert promoted.json()["status"] == "approved"

    async def test_public_create_memory_endpoint(self, client, app_module):
        with patch.object(app_module.memory_service, "create_memory") as mock_create:
            mock_create.return_value = {
                "memory": {
                    "memory_id": "mem_1",
                    "workspace_id": "default",
                    "user_id": "user_1",
                    "agent_id": "agent_1",
                    "session_id": "sess_1",
                    "content": "Alice manages Seoul retail.",
                    "metadata": {"source": "note"},
                    "status": "stored",
                    "created_at": "2026-03-12T00:00:00+00:00",
                    "updated_at": "2026-03-12T00:00:00+00:00",
                    "database": "kgnormal",
                },
                "ingest_summary": {"database": "kgnormal", "entities_detected": 2, "relations_detected": 1},
            }
            response = await client.post(
                "/api/memories",
                json={
                    "workspace_id": "default",
                    "user_id": "user_1",
                    "agent_id": "agent_1",
                    "session_id": "sess_1",
                    "content": "Alice manages Seoul retail.",
                    "metadata": {"source": "note"},
                },
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["memory"]["memory_id"] == "mem_1"
            assert payload["trace_id"]

    async def test_public_create_memory_resolves_approved_artifact(self, client, app_module):
        with patch.object(app_module.memory_service, "create_memory") as mock_create:
            with patch.object(app_module, "resolve_approved_artifact_payload") as mock_resolve:
                mock_resolve.return_value = {
                    "ontology_candidate": {"ontology_name": "approved", "classes": [], "relationships": []},
                    "shacl_candidate": {"shapes": []},
                    "vocabulary_candidate": {"schema_version": "vocabulary.v2", "profile": "skos", "terms": []},
                }
                mock_create.return_value = {
                    "memory": {
                        "memory_id": "mem_2",
                        "workspace_id": "default",
                        "content": "Approved memory",
                        "metadata": {},
                        "status": "stored",
                        "created_at": "2026-03-12T00:00:00+00:00",
                        "updated_at": "2026-03-12T00:00:00+00:00",
                        "database": "kgnormal",
                    },
                    "ingest_summary": {"database": "kgnormal", "entities_detected": 1, "relations_detected": 0},
                }
                response = await client.post(
                    "/api/memories",
                    json={
                        "workspace_id": "default",
                        "content": "Approved memory",
                        "approved_artifact_id": "sa_approved_1",
                    },
                )
                assert response.status_code == 200
                assert mock_resolve.call_count == 1
                _, kwargs = mock_create.call_args
                assert kwargs["approved_artifacts"]["ontology_candidate"]["ontology_name"] == "approved"

    async def test_public_memory_search_endpoint(self, client, app_module):
        with patch.object(app_module.memory_service, "search_memories") as mock_search:
            mock_search.return_value = {
                "results": [
                    {
                        "memory_id": "mem_1",
                        "content": "Alice manages Seoul retail.",
                        "content_preview": "Alice manages Seoul retail.",
                        "metadata": {"source": "note"},
                        "score": 0.93,
                        "reasons": ["entity_match", "fulltext"],
                        "matched_entities": ["Seoul"],
                        "database": "kgnormal",
                        "status": "active",
                    }
                ],
                "semantic_context": {"entities": ["Seoul"], "matches": {}, "unresolved_entities": []},
                "ontology_context_mismatch": {"mismatch": False, "databases": []},
            }
            response = await client.post(
                "/api/memories/search",
                json={"workspace_id": "default", "query": "Who manages Seoul retail?", "limit": 3},
            )
            assert response.status_code == 200
            payload = response.json()
            assert payload["results"][0]["memory_id"] == "mem_1"
            assert payload["ontology_context_mismatch"]["mismatch"] is False
            assert payload["trace_id"]

    async def test_public_memory_get_endpoint(self, client, app_module):
        with patch.object(app_module.memory_service, "get_memory") as mock_get:
            mock_get.return_value = {
                "memory_id": "mem_1",
                "workspace_id": "default",
                "content": "Alice manages Seoul retail.",
                "content_preview": "Alice manages Seoul retail.",
                "metadata": {"source": "note"},
                "status": "active",
                "created_at": "2026-03-12T00:00:00+00:00",
                "updated_at": "2026-03-12T00:00:00+00:00",
                "database": "kgnormal",
                "entities": [{"id": "n1", "labels": ["Person"], "name": "Alice"}],
            }
            response = await client.get("/api/memories/mem_1?workspace_id=default")
            assert response.status_code == 200
            payload = response.json()
            assert payload["memory"]["memory_id"] == "mem_1"
            assert payload["memory"]["entities"][0]["name"] == "Alice"

    async def test_public_memory_archive_endpoint(self, client, app_module):
        with patch.object(app_module.memory_service, "archive_memory") as mock_archive:
            mock_archive.return_value = {
                "memory_id": "mem_1",
                "workspace_id": "default",
                "database": "kgnormal",
                "status": "archived",
                "archived_at": "2026-03-12T01:00:00+00:00",
                "archived_nodes": 3,
            }
            response = await client.delete("/api/memories/mem_1?workspace_id=default")
            assert response.status_code == 200
            payload = response.json()
            assert payload["status"] == "archived"
            assert payload["archived_nodes"] == 3

    async def test_public_memory_chat_endpoint(self, client, app_module):
        with patch.object(app_module.graph_registry, "get_graph") as mock_get_graph:
            with patch.object(app_module.memory_service, "chat_from_memories") as mock_chat:
                mock_get_graph.return_value = types.SimpleNamespace(database="kgnormal")
                mock_chat.return_value = {
                    "assistant_message": "Alice manages Seoul retail.",
                    "memory_hits": [{"memory_id": "mem_1", "score": 0.93, "database": "kgnormal"}],
                    "search_results": [
                        {
                            "memory_id": "mem_1",
                            "content": "Alice manages Seoul retail.",
                            "content_preview": "Alice manages Seoul retail.",
                            "metadata": {"source": "note"},
                            "score": 0.93,
                            "reasons": ["entity_match"],
                            "matched_entities": ["Seoul"],
                            "database": "kgnormal",
                            "status": "active",
                        }
                    ],
                    "semantic_context": {"entities": ["Seoul"], "matches": {}, "unresolved_entities": []},
                    "evidence_bundle": {
                        "intent_id": "responsibility_lookup",
                        "grounded_slots": ["owner_or_operator", "target_entity"],
                        "slot_fills": {"owner_or_operator": "Alice", "target_entity": "Seoul Retail"},
                    },
                    "ontology_context_mismatch": {"mismatch": True, "databases": []},
                }
                response = await client.post(
                    "/api/chat",
                    json={
                        "workspace_id": "default",
                        "message": "What do we know about Seoul retail?",
                        "graph_ids": ["kgnormal"],
                    },
                )
                assert response.status_code == 200
                payload = response.json()
                assert payload["assistant_message"] == "Alice manages Seoul retail."
                assert payload["memory_hits"][0]["memory_id"] == "mem_1"
                assert payload["evidence_bundle"]["intent_id"] == "responsibility_lookup"
                assert payload["evidence_bundle"]["slot_fills"]["owner_or_operator"] == "Alice"
                assert payload["ontology_context_mismatch"]["mismatch"] is True
                _, kwargs = mock_chat.call_args
                assert kwargs["databases"] == ["kgnormal"]


class TestQueryValidation:
    """Test request validation."""

    def test_query_request_model(self):
        from pydantic import BaseModel, Field, ValidationError

        class QueryRequest(BaseModel):
            query: str = Field(..., max_length=2000)
            user_id: str = "user_default"

        req = QueryRequest(query="test query")
        assert req.query == "test query"
        assert req.user_id == "user_default"

        with pytest.raises(ValidationError):
            QueryRequest(query="x" * 2001)

        with pytest.raises(ValidationError):
            QueryRequest()


    def test_execute_cypher_tool_enforces_tool_budget(self, app_module):
        wrapper = types.SimpleNamespace(
            context=app_module.ServerContext(
                user_id="user_default",
                workspace_id="default",
                allowed_databases=["kgnormal"],
                tool_budget=1,
            )
        )

        fake_proxy = types.SimpleNamespace(query=MagicMock(return_value=[{"ok": 1}]))
        with patch.object(app_module, "query_proxy", fake_proxy), patch.object(
            app_module.graph_registry,
            "find_by_database",
            return_value=types.SimpleNamespace(vocabulary_profile="default"),
        ):
            first = app_module.execute_cypher_tool(wrapper, "RETURN 1", database="kgnormal")
            second = app_module.execute_cypher_tool(wrapper, "RETURN 1", database="kgnormal")

        assert first == '[{"ok": 1}]'
        assert "Tool budget exhausted" in second
        request = fake_proxy.query.call_args.args[0]
        assert request.workspace_id == "default"
        assert request.database == "kgnormal"


@pytest.mark.anyio
class TestAuthOnMode:
    """seocho-6gt: end-to-end enforcement when SEOCHO_AUTH_MODE=token.

    Auth is wired (PrincipalMiddleware + require_runtime_permission) but had no
    ON-mode e2e coverage. The middleware reads the mode per request, so flipping
    the env mid-test exercises the real token path.
    """

    @staticmethod
    def _token(role, workspace_id="default", subject="u"):
        from runtime.identity import issue_token
        return issue_token("e2e-secret", subject=subject, role=role, workspace_id=workspace_id)

    @staticmethod
    def _enable(monkeypatch):
        monkeypatch.setenv("SEOCHO_AUTH_MODE", "token")
        monkeypatch.setenv("SEOCHO_AUTH_SECRET", "e2e-secret")

    async def test_missing_token_is_401(self, client, monkeypatch):
        self._enable(monkeypatch)
        resp = await client.get("/databases")
        assert resp.status_code == 401

    async def test_bad_token_is_401(self, client, monkeypatch):
        self._enable(monkeypatch)
        resp = await client.get("/databases", headers={"Authorization": "Bearer garbage"})
        assert resp.status_code == 401

    async def test_viewer_denied_write_action_is_403(self, client, monkeypatch):
        self._enable(monkeypatch)
        # viewer lacks run_agent -> 403 fires before the agent runs
        resp = await client.post(
            "/run_agent_semantic",
            json={"query": "hi", "workspace_id": "default"},
            headers={"Authorization": f"Bearer {self._token('viewer')}"},
        )
        assert resp.status_code == 403

    async def test_cross_workspace_principal_is_403(self, client, monkeypatch):
        self._enable(monkeypatch)
        # user scoped to 'acme' may not act on 'other' (workspace ownership)
        resp = await client.get(
            "/databases",
            params={"workspace_id": "other"},
            headers={"Authorization": f"Bearer {self._token('user', workspace_id='acme')}"},
        )
        assert resp.status_code == 403

    async def test_in_scope_user_is_allowed(self, client, monkeypatch):
        self._enable(monkeypatch)
        # user@default, read_databases on its own workspace -> allowed
        resp = await client.get(
            "/databases",
            params={"workspace_id": "default"},
            headers={"Authorization": f"Bearer {self._token('user', workspace_id='default')}"},
        )
        assert resp.status_code == 200


@pytest.mark.anyio
async def test_preflight_does_not_advertise_credentials(
    client: httpx.AsyncClient, app_module: types.ModuleType
) -> None:
    origin = next(
        (item for item in app_module._cors_origins if item != "*"), "http://localhost:8501"
    )
    response = await client.options(
        "/api/chat",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Content-Type",
        },
    )
    if app_module._cors_origins:
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] in {origin, "*"}
    else:
        assert response.status_code == 400
    assert "access-control-allow-credentials" not in response.headers


def test_graph_scope_distinguishes_omitted_from_empty(app_module, monkeypatch):
    from extraction.config import DatabaseRegistry, GraphRegistry, GraphTarget

    dbs = DatabaseRegistry()
    graphs = GraphRegistry(dbs, [GraphTarget(graph_id="books", database="library")])
    monkeypatch.setattr(app_module, "graph_registry", graphs)
    monkeypatch.setattr(app_module, "db_registry", dbs)
    assert app_module._resolve_graph_scope(None) == (["books"], ["library"])
    for requested in ([], ["unknown"], ["kgfibo"], ["books", "unknown"]):
        with pytest.raises(app_module.HTTPException) as caught:
            app_module._resolve_graph_scope(requested)
        assert caught.value.status_code == 400


@pytest.mark.asyncio
async def test_lifespan_runs_startup_once(app_module, monkeypatch):
    startup = AsyncMock()
    monkeypatch.setattr(app_module, "_startup", startup)
    async with app_module.app.router.lifespan_context(app_module.app):
        startup.assert_awaited_once()
    startup.assert_awaited_once()


def test_schema_obeys_resolved_scope(app_module, monkeypatch):
    get_schema = MagicMock(return_value="ok")
    monkeypatch.setattr(app_module, "get_schema_impl", get_schema)
    wrapper = types.SimpleNamespace(context=app_module.ServerContext(
        user_id="u", workspace_id="w", allowed_databases=["library"],
    ))
    assert "outside" in app_module.get_schema_tool(wrapper, database="foreign")
    get_schema.assert_not_called()
    assert app_module.get_schema_tool(wrapper, database="library") == "ok"


def test_tools_default_only_to_the_single_allowed_database(app_module, monkeypatch):
    get_schema = MagicMock(return_value="ok")
    proxy = types.SimpleNamespace(query=MagicMock(return_value=[]))
    monkeypatch.setattr(app_module, "get_schema_impl", get_schema)
    monkeypatch.setattr(app_module, "query_proxy", proxy)
    wrapper = types.SimpleNamespace(context=app_module.ServerContext(
        user_id="u", workspace_id="w", allowed_databases=["library"],
    ))
    assert "outside" in app_module.execute_cypher_tool(wrapper, "RETURN 1", database="neo4j")
    proxy.query.assert_not_called()
    assert app_module.get_schema_tool(wrapper) == "ok"
    get_schema.assert_called_once_with("library")
    assert app_module.execute_cypher_tool(wrapper, "RETURN 1") == "[]"
    assert proxy.query.call_args.args[0].database == "library"
    wrapper.context.allowed_databases = ["library", "catalog"]
    assert "specify" in app_module.get_schema_tool(wrapper).lower()
    assert "specify" in app_module.execute_cypher_tool(wrapper, "RETURN 1").lower()
    assert proxy.query.call_count == get_schema.call_count == 1


@pytest.fixture
def shared_database(
    app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> MagicMock:
    """Two graphs use the same database and different drivers and profiles."""
    from extraction import graph_connector
    from extraction.config import DatabaseRegistry, GraphRegistry
    from runtime import memory_service, server_runtime
    from seocho.query.query_proxy import QueryProxy

    dbs = DatabaseRegistry()
    graphs = GraphRegistry(dbs)
    for name in ("east", "west"):
        graphs.register(name, database="books", uri=f"bolt://{name}", vocabulary_profile=name)
    for module in (app_module, graph_connector, memory_service, server_runtime):
        monkeypatch.setattr(module, "graph_registry", graphs)
        monkeypatch.setattr(module, "db_registry", dbs)

    def driver(uri: str, user: str, password: str) -> MagicMock:
        result = MagicMock()
        session = result.session.return_value.__enter__.return_value
        session.run.return_value = [MagicMock(data=lambda: {"source": uri})]
        return result

    dispatch = MagicMock(side_effect=driver)
    connector = graph_connector.MultiGraphConnector()
    monkeypatch.setattr(connector, "_get_driver", dispatch)
    proxy = QueryProxy(connector, enforce_workspace_filter=False)
    monkeypatch.setattr(app_module, "query_proxy", proxy)
    return dispatch


def test_tools_distinguish_graphs_sharing_a_database(
    app_module: types.ModuleType, shared_database: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    schema = MagicMock(return_value="west schema")
    monkeypatch.setattr(app_module, "get_schema_impl", schema)
    scope = app_module.ServerContext(
        user_id="reader", workspace_id="ws", allowed_databases=["books"],
        allowed_graph_ids=["west"],
    )
    wrapper = types.SimpleNamespace(context=scope)
    assert "outside" in app_module.get_schema_tool(wrapper, graph_id="east")
    assert "outside" in app_module.execute_cypher_tool(wrapper, "RETURN 1", graph_id="east")
    assert "does not match" in app_module.execute_cypher_tool(
        wrapper, "RETURN 1", database="neo4j", graph_id="west"
    )
    schema.assert_not_called()
    shared_database.assert_not_called()
    assert scope.tool_invocations == 0
    assert app_module.get_schema_tool(wrapper) == "west schema"
    schema.assert_called_once_with("books", graph_id="west")
    assert app_module.execute_cypher_tool(wrapper, "RETURN 1") == '[{"source": "bolt://west"}]'

    scope.allowed_graph_ids = ["west", "east"]
    assert "Ambiguous" in app_module.get_schema_tool(wrapper)
    assert "Ambiguous" in app_module.execute_cypher_tool(wrapper, "RETURN 1", database="books")
    assert scope.tool_invocations == 1
    assert app_module.execute_cypher_tool(wrapper, "RETURN 1", graph_id="east") == (
        '[{"source": "bolt://east"}]'
    )
    assert [call.args[0] for call in shared_database.call_args_list] == ["bolt://west", "bolt://east"]


@pytest.mark.anyio
async def test_ambiguous_graph_scope_fails_before_dispatch(
    client: httpx.AsyncClient, shared_database: MagicMock
) -> None:
    for path, scope in (
        ("/run_agent", {"graph_ids": ["books"]}),
        ("/run_agent", {"graph_ids": ["east", "west"]}),
        ("/run_agent_semantic", {"databases": ["books"]}),
        ("/run_agent_semantic", {"graph_ids": ["west"], "databases": ["neo4j"]}),
    ):
        response = await client.post(path, json={"query": "Who wrote this?", **scope})
        assert response.status_code == 400, response.text
    shared_database.assert_not_called()


def test_semantic_reads_and_ontology_probes_use_graph_ids(
    app_module: types.ModuleType, shared_database: MagicMock
) -> None:
    from runtime.memory_service import GraphMemoryService

    for graph_id in ("west", "east"):
        flow = app_module._semantic_flow_for_scope("ws", [graph_id], ["books"])
        metadata = flow.constraint_builder.build_for_database("books", workspace_id="ws")
        assert metadata["graph_id"] == metadata["vocabulary_profile"] == graph_id
        assert flow.resolver.connector.query("RETURN 1", database="books") == [
            {"source": f"bolt://{graph_id}"}
        ]
        with pytest.raises(ValueError, match="outside"):
            flow.resolver.connector.query("RETURN 1", database="other")

    service = GraphMemoryService(
        db_manager=None, runtime_raw_ingestor=None, semantic_agent_flow=None,
        query_proxy=app_module.query_proxy,
    )
    status = service.ontology_context_mismatch(
        workspace_id="ws", databases=["books"], graph_ids=["east", "west"]
    )
    assert [row["graph_id"] for row in status["databases"]] == ["east", "west"]
    assert [call.args[0] for call in shared_database.call_args_list] == [
        "bolt://west", "bolt://east", "bolt://east", "bolt://west"
    ]


@pytest.mark.anyio
async def test_enforced_routes_use_tools_and_skip_unsupported_preflight(
    client: httpx.AsyncClient, app_module: types.ModuleType,
    shared_database: MagicMock, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from runtime.memory_service import GraphMemoryService

    proxy = app_module.query_proxy
    monkeypatch.setattr(proxy, "_enforce_workspace_filter", True)
    monkeypatch.setattr(app_module, "memory_service", GraphMemoryService(
        db_manager=None, runtime_raw_ingestor=None, semantic_agent_flow=None,
        query_proxy=proxy,
    ))
    runtime = MagicMock()
    runtime.trace.return_value = nullcontext()
    runtime.run = AsyncMock(return_value=types.SimpleNamespace(final_output="ok", chat_history=[]))
    monkeypatch.setattr(app_module, "get_agents_runtime", lambda: runtime)
    request = {"query": "Who wrote this?", "graph_ids": ["west"], "workspace_id": "library"}
    response = await client.post("/run_agent_semantic", json=request)
    assert response.status_code == 400
    assert "workspace enforcement" in response.text
    shared_database.assert_not_called()

    response = await client.post("/run_agent", json=request)
    assert response.status_code == 200
    assert runtime.run.await_args.kwargs["context"].allowed_graph_ids == ["west"]
    assert shared_database.call_args.args[0] == "bolt://west"  # scoped ontology summary

    factory = MagicMock()
    factory.create_agents_for_graphs.return_value = [
        {"graph": "west", "database": "books", "status": "ready", "reason": "created"}
    ]
    factory.get_agents_for_graphs.return_value = {"west": types.SimpleNamespace(graph_database="books")}
    monkeypatch.setattr(app_module, "agent_factory", factory)
    debate = MagicMock()
    debate.run_debate = AsyncMock(return_value={"response": "ok", "trace_steps": [], "debate_results": []})
    monkeypatch.setattr(app_module, "DebateOrchestrator", MagicMock(return_value=debate))
    response = await client.post("/run_debate", json=request)
    assert response.status_code == 200, response.text
    scope = debate.run_debate.await_args.args[1]
    assert scope.allowed_graph_ids == ["west"]
    assert scope.semantic_agent_flow is None and not scope.semantic_flows_by_graph
    assert [call.args[0] for call in shared_database.call_args_list] == ["bolt://west", "bolt://west"]
