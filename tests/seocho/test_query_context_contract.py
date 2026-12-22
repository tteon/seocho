"""Public SDK contracts for answer preferences with recording graph and model I/O."""

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import aclosing, closing
from copy import deepcopy
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest

from seocho import NodeDef, Ontology, P, RelDef, Seocho
from seocho.client_async import AsyncSeocho
from seocho.memory.agent import EvidenceQuery
from seocho.query.arbiter import OntologyManifest
from seocho.semantic_layer import ConceptRegistry, ExactEntityResolver, MetricConcept
from seocho.store.llm import LLMResponse


CONTEXT = {"role": "contract-test analyst", "focus": ["evidence gaps"]}
BLANK = {"constraints": {"focus": [None, "  ", "\x00\t" * 2001]}}
MARKER = "query_context_in_prompt"
EXPLAIN = "Explain the impact of the reported revenue on the business."
SCALAR = "What was Apple Inc.'s total revenue for fiscal year 2024?"
FINANCE_ROWS = [
    {"company": "Apple Inc.", "metric_name": "revenue", "year": "2024", "value": 391035000000},
    {"company": "Other company", "metric_name": "revenue", "year": "2024", "value": 1000000},
]


class RecordingLLM:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.fail_synthesis = False
        self.slots = {"intent": "metric_lookup", "metric_surface": "total revenue",
                      "entity_surface": "Apple Inc.", "period": "FY2024"}

    def complete(self, **kwargs: Any) -> LLMResponse:
        self.calls.append(deepcopy(kwargs))
        task = kwargs.get("task_hint")
        if task == "answer_synthesis":
            if self.fail_synthesis:
                raise RuntimeError("synthesis unavailable")
            text = "Final answer"
        elif task == "intent_classification":
            text = json.dumps({"intent": "financial_metric_lookup", "anchor_entity": "Apple Inc.",
                               "anchor_label": "Company", "metric_name": "revenue", "years": ["2024"]})
        else:
            text = json.dumps(self.slots)
        return LLMResponse(text=text, model="contract-test")


class RecordingGraph:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.rows = deepcopy(FINANCE_ROWS)
        self.periods = ["fiscal:2024:FY"]
        self.observations = [{"value": 391035000000, "unit": "USD", "period": self.periods[0]}]
        self.chunk = ""
        self.hashes: list[str] = []

    def get_schema(self, *, database: str) -> dict[str, Any]:
        self.calls.append({"schema": database})
        return {"labels": ["Company", "FinancialMetric"], "relationship_types": ["REPORTED"]}

    def query(self, cypher: str, **kwargs: Any) -> list[dict[str, Any]]:
        if "raw_context_hashes" in cypher:
            rows = [{"raw_context_hashes": self.hashes, "scoped_nodes": len(self.hashes),
                     "missing_context_nodes": 0}]
        elif "AS periods" in cypher:
            rows = [{"periods": self.periods}]
        elif ":Observation" in cypher:
            rows = self.observations
        elif ":Chunk" in cypher:
            rows = [{"text": self.chunk}]
        else:
            rows = self.rows
        self.calls.append(deepcopy({"cypher": cypher, "rows": rows, **kwargs}))
        return deepcopy(rows)


@pytest.fixture(autouse=True)
def controlled_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("SEOCHO_ROUTE_PROFILE", "SEOCHO_MULTI_PLAN", "SEOCHO_PLAN_GATE",
                "SEOCHO_CHUNK_FALLBACK", "SEOCHO_DETERMINISTIC_FINANCIAL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "0")
    monkeypatch.setenv("SEOCHO_VERIFIED_FINANCIAL_ANSWER", "1")
    monkeypatch.setenv("SEOCHO_ANSWER_SHAPE", "1")
    monkeypatch.setenv("SEOCHO_TRACE_BACKEND", "none")


def local_client(**options: Any) -> Seocho:
    ontology = Ontology(
        name="finance",
        nodes={
            "Company": NodeDef(properties={"name": P(str, unique=True)}),
            "FinancialMetric": NodeDef(properties={"name": P(str), "value": P(str), "year": P(str)}),
        },
        relationships={"REPORTED": RelDef(source="Company", target="FinancialMetric")},
    )
    return Seocho(ontology=ontology, graph_store=RecordingGraph(), llm=RecordingLLM(),
                  workspace_id="context-contract", **options)


def compare_requests(client: Seocho, question: str, *, included: bool, **options: Any) -> None:
    """Repeat a real lookup on the same client and compare all I/O in order."""
    baseline = client.ask_response(question, **options)
    graph, model = client.graph_store.calls, client.llm.calls
    before_graph, before_model = list(graph), list(model)
    assert MARKER not in baseline.answer_envelope
    result = client.ask_response(question, query_context=CONTEXT, **options)
    assert result.answer_envelope[MARKER] is included
    assert result.answer_envelope["evidence_bundle"] == baseline.answer_envelope["evidence_bundle"]
    assert result.semantic_context == baseline.semantic_context
    assert graph[len(before_graph):] == before_graph
    after_model = model[len(before_model):]
    if not included:
        assert after_model == before_model
        assert result.response == baseline.response
        return
    assert after_model[:-1] == before_model[:-1]
    assert [call.get("task_hint") for call in after_model].count("answer_synthesis") == 1
    final = after_model[-1]
    assert final["task_hint"] == "answer_synthesis"
    assert {**final, "user": before_model[-1]["user"]} == before_model[-1]
    assert final["user"].startswith(before_model[-1]["user"])
    assert final["user"].count(CONTEXT["role"]) == 1
    assert "evidence gaps" in final["user"]


@pytest.mark.parametrize("mode", [None, "graph_cot"])
def test_only_the_final_user_prompt_changes(
    monkeypatch: pytest.MonkeyPatch, mode: str | None,
) -> None:
    # The flag alone does not enable finance. Graph-CoT bypasses even an explicit profile.
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    profile = "finance" if mode else "default"
    with closing(local_client(ontology_profile=profile)) as client:
        compare_requests(client, EXPLAIN, included=True, query_mode=mode)
        assert json.dumps(FINANCE_ROWS) in client.llm.calls[-1]["user"]
        assert client.ask(EXPLAIN, query_context=CONTEXT, query_mode=mode) == "Final answer"
        assert CONTEXT["role"] in client.llm.calls[-1]["user"]
        assert CONTEXT["role"] not in client.llm.calls[-1]["system"]
        client.ask(EXPLAIN, query_mode=mode)
        assert CONTEXT["role"] not in client.llm.calls[-1]["user"]


def test_ontology_override_is_scoped_to_one_database() -> None:
    with closing(local_client()) as client:
        client.register_ontology("books", Ontology(
            name="library", nodes={"Book": NodeDef(properties={"title": P(str)})}, relationships={},
        ))
        client.ask(EXPLAIN, database="books", query_context=CONTEXT)
        assert '"library" graph' in client.llm.calls[-1]["system"]
        client.ask(EXPLAIN, database="reports")
        assert '"finance" graph' in client.llm.calls[-1]["system"]
        assert CONTEXT["role"] not in str(client.llm.calls[-1])


async def test_interleaved_responses_keep_their_own_provenance_and_preferences(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with closing(local_client()) as base:
        client = AsyncSeocho(ontology=base.ontology, graph_store=base.graph_store, llm=base.llm,
                             workspace_id="context-contract")
        async with aclosing(client):
            engine = client._client._engine
            ask_result = engine.ask_result
            ready, resume = threading.Event(), threading.Event()

            def pause_after_query(question: str, **kwargs: Any) -> Any:
                result = ask_result(question, **kwargs)
                if kwargs["database"] == "first":
                    ready.set()
                    assert resume.wait(5)
                return result

            # Finish a second request between retrieval and envelope creation.
            monkeypatch.setattr(engine, "ask_result", pause_after_query)
            pending = asyncio.create_task(
                client.ask_response(EXPLAIN, database="first", query_context=CONTEXT)
            )
            try:
                assert await asyncio.to_thread(ready.wait, 5)
                second = await client.ask_response(EXPLAIN, database="second")
            finally:
                resume.set()
            first = await pending
            for db, response in (("first", first), ("second", second)):
                provenance = response.answer_envelope["evidence_bundle"]["provenance"]
                assert provenance[0]["database"] == db
            assert first.answer_envelope[MARKER] is True
            assert MARKER not in second.answer_envelope
            assert sum(CONTEXT["role"] in str(call) for call in base.llm.calls) == 1


def test_local_plan_keeps_its_answer_during_a_contextual_ask(monkeypatch: pytest.MonkeyPatch) -> None:
    with closing(local_client()) as client:
        ask_result = client._engine.ask_result

        def interleave(question: str, **kwargs: Any) -> Any:
            result = ask_result(question, **kwargs)
            if kwargs["database"] == "reports":
                client.ask(EXPLAIN, database="other", query_context=CONTEXT)
            return result

        monkeypatch.setattr(client._engine, "ask_result", interleave)
        plan = client.execute({"query": SCALAR, "targets": [{"graph_id": "reports"}]})
        assert plan.answer_envelope["answer"] == plan.response
        assert plan.answer_envelope["answer_source"] == "deterministic"
        assert client.last_query_metadata["database"] == "other"


def test_computed_answer_is_not_rewritten() -> None:
    with closing(local_client()) as client:
        compare_requests(client, SCALAR, included=False)
        assert client.last_query_metadata["answer_envelope"]["answer_source"] == "deterministic"
        assert [call.get("task_hint") for call in client.llm.calls] == ["intent_classification"] * 2


def test_terse_synthesis_keeps_the_format_directive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEOCHO_VERIFIED_FINANCIAL_ANSWER", "0")
    with closing(local_client()) as client:
        compare_requests(client, SCALAR, included=False)
        assert "Output format requirement" in client.llm.calls[-1]["user"]


@pytest.mark.parametrize("rows, included", [([], False), ([{"value": None}], False), ([{"count": 0}], True)])
def test_only_meaningful_rows_supply_evidence(rows: list[dict[str, Any]], included: bool) -> None:
    with closing(local_client()) as client:
        client.graph_store.rows = rows
        compare_requests(client, EXPLAIN, included=included)
        assert client.llm.calls[-1].get("task_hint") == "answer_synthesis"


@pytest.mark.parametrize("source", ["vector", "chunk"])
@pytest.mark.parametrize("text", ["  ", "Revenue increased in 2024."])
def test_fallback_labels_alone_do_not_count_as_evidence(
    monkeypatch: pytest.MonkeyPatch, source: str, text: str,
) -> None:
    vector = Mock() if source == "vector" else None
    if vector is not None:
        vector.search.return_value = [SimpleNamespace(text=text)]
    else:
        monkeypatch.setenv("SEOCHO_CHUNK_FALLBACK", "1")
    with closing(local_client(vector_store=vector)) as client:
        client.graph_store.rows = []
        client.graph_store.chunk = text
        compare_requests(client, EXPLAIN, included=bool(text.strip()))
        if vector is not None:
            assert vector.search.call_count == 2
            assert vector.search.call_args_list[0] == vector.search.call_args_list[1]
            line = f"[Vector result] {text}"
        else:
            assert any(":Chunk" in c.get("cypher", "") for c in client.graph_store.calls)
            line = f"[Graph chunk] {text.strip()}"
        prompts = [c["user"] for c in client.llm.calls if c.get("task_hint") == "answer_synthesis"]
        assert len(prompts) == 2
        assert all(line in prompt.splitlines() for prompt in prompts)


def test_blocked_ontology_never_receives_preferences(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEOCHO_ONTOLOGY_DRIFT_POLICY", "block")
    with closing(local_client()) as client:
        client.graph_store.hashes = ["old-schema"]
        compare_requests(client, EXPLAIN, included=False)
        assert client.last_query_metadata["ontology_context_mismatch"]["blocked"]


def test_explicit_finance_observation_is_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    with closing(local_client(ontology_profile="finance")) as client:
        compare_requests(client, SCALAR, included=False)
        assert client.last_query_metadata["answer_source"] == "observation"
        assert len(client.graph_store.calls) == 4  # probe and exact lookup per request
        assert len(client.llm.calls) == 2  # decomposition only


@pytest.mark.parametrize("clarify", [False, True])
def test_library_manifest_keeps_its_route_and_scope(
    monkeypatch: pytest.MonkeyPatch, clarify: bool,
) -> None:
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    manifest = OntologyManifest(
        "library", ConceptRegistry((MetricConcept("loans", "Loans", (), "count"),)),
        ExactEntityResolver({"North": "site:001"}),
    )
    with closing(local_client(observation_manifests=[manifest])) as client:
        client.llm.slots.update(metric_surface="loans", entity_surface="North", period="calendar 2024")
        client.graph_store.periods = ["calendar:2023:FY" if clarify else "calendar:2024:FY"]
        client.graph_store.observations = [{"value": 123, "period": "calendar:2024:FY", "unit": "loans"}]
        compare_requests(client, "North loans in calendar 2024", included=False, database="books")
        meta = client.last_query_metadata
        assert meta["semantic_context"] == {
            "ontology_id": "library", "route": "CLARIFY" if clarify else "STRUCTURED",
        }
        assert "cypher" not in meta
        assert len(client.llm.calls) == 2
        assert len(client.graph_store.calls) == (2 if clarify else 4)
        for call in client.graph_store.calls:
            assert call["database"] == "books" and call["enforce_workspace_filter"]
            assert call["workspace_id"] == call["params"]["workspace_id"] == "context-contract"


def test_empty_observation_falls_through_to_existing_synthesis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    with closing(local_client(ontology_profile="finance")) as client:
        client.graph_store.observations = []
        compare_requests(client, EXPLAIN, included=True)
        assert ":Observation" in client.graph_store.calls[1]["cypher"]
        assert client.graph_store.calls[1]["rows"] == []


def test_failed_synthesis_does_not_repeat_retrieval() -> None:
    with closing(local_client()) as client:
        client.ask(EXPLAIN)
        graph = list(client.graph_store.calls)
        client.llm.fail_synthesis = True
        with pytest.raises(RuntimeError, match="synthesis unavailable"):
            client.ask(EXPLAIN, query_context=CONTEXT)
        assert client.graph_store.calls == graph * 2
        assert len(client.llm.calls) == 4


@pytest.mark.parametrize("source", ["plan_error", "execution_error"])
def test_query_errors_do_not_trigger_synthesis(monkeypatch: pytest.MonkeyPatch, source: str) -> None:
    with closing(local_client()) as client:
        if source == "plan_error":
            failure = Mock(return_value=("", {}))
            monkeypatch.setattr("seocho.query.planner.CypherBuilder.build", failure)
        else:
            failure = Mock(side_effect=RuntimeError("graph unavailable"))
            monkeypatch.setattr(client.graph_store, "query", failure)
        compare_requests(client, EXPLAIN, included=False)
        assert client.last_query_metadata["answer_envelope"]["answer_source"] == source
        assert failure.call_count == 2 and failure.call_args_list[0] == failure.call_args_list[1]
        assert [c.get("task_hint") for c in client.llm.calls] == ["intent_classification"] * 2


@pytest.mark.parametrize("context", [None, {}, BLANK])
def test_empty_context_preserves_exact_prompts(context: Any) -> None:
    with closing(local_client()) as client:
        baseline = client.ask(EXPLAIN)
        graph, model = list(client.graph_store.calls), list(client.llm.calls)
        result = client.ask_response(EXPLAIN, query_context=context)
        assert result.response == baseline and MARKER not in result.answer_envelope
        assert client.graph_store.calls == graph * 2
        assert client.llm.calls == model * 2


@pytest.mark.parametrize("context", ["raw prompt", {"role": 3}, {"focus": "a" * 2001}])
def test_invalid_context_precedes_all_lookups(monkeypatch: pytest.MonkeyPatch, context: Any) -> None:
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    with closing(local_client(ontology_profile="finance")) as client:
        with pytest.raises(ValueError, match="query_context"):
            client.ask(SCALAR, query_context=context)
        assert client.graph_store.calls == client.llm.calls == []


def test_structured_rejection_precedes_semantic_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    with closing(local_client(ontology_profile="finance")) as client:
        with pytest.raises(ValueError, match="query_context"):
            client.ask(SCALAR, engine="structured", query_context=CONTEXT)
        assert client.graph_store.calls == client.llm.calls == []


def test_blank_context_preserves_structured_execution() -> None:
    with closing(local_client()) as client:
        client._engine._structured_cypher_generator = lambda question, schema: (
            "MATCH (c:Company {_workspace_id:$workspace_id}) RETURN c.name AS name LIMIT $limit"
        )
        client._engine._structured_synthesizer = lambda question, rows: "Structured answer"
        assert client.ask(EXPLAIN, engine="structured") == "Structured answer"
        graph = list(client.graph_store.calls)
        result = client.ask_response(EXPLAIN, engine="structured", query_context=BLANK)
        assert result.response == "Structured answer" and MARKER not in result.answer_envelope
        assert client.graph_store.calls == graph * 2


@pytest.mark.parametrize("options", [{}, {"database": "books"}, {"evidence": EvidenceQuery()}])
def test_remote_rejection_precedes_http(options: dict[str, Any]) -> None:
    session = Mock()
    with closing(Seocho(base_url="http://localhost:8001", session=session)) as client:
        with pytest.raises(ValueError, match="query_context"):
            client.ask(EXPLAIN, query_context=CONTEXT, **options)
        session.request.assert_not_called()


@pytest.mark.parametrize("options", [{}, {"evidence": EvidenceQuery()}])
def test_blank_context_preserves_http_requests(options: dict[str, Any]) -> None:
    session = Mock()
    session.request.return_value.status_code = 200
    session.request.return_value.json.return_value = {"response": "Remote answer", "status": "stale"}
    with closing(Seocho(base_url="http://localhost:8001", session=session)) as client:
        baseline = client.ask(EXPLAIN, **options)
        result = client.ask_response(EXPLAIN, query_context=BLANK, **options)
        assert result.response == baseline and MARKER not in result.answer_envelope
        assert session.request.call_count == 2
        assert session.request.call_args_list[0] == session.request.call_args_list[1]


def test_ontology_agent_rejection_precedes_evidence_lookup() -> None:
    agent = Mock()
    with closing(Seocho(ontology_agent=agent, workspace_id="w", user_id="user",
                        agent_id="agent", session_id="session")) as client:
        with pytest.raises(ValueError, match="query_context"):
            client.ask_response(EXPLAIN, evidence=EvidenceQuery(), query_context=CONTEXT)
        agent.ask.assert_not_called()
