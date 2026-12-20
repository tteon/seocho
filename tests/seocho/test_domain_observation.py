"""Local, scripted checks for routing and compiling observation manifests."""

import json
from types import SimpleNamespace

import pytest

from seocho.query.arbiter import OntologyManifest
from seocho.query.semantic_query import clarification_message, semantic_answer
from seocho.semantic_layer import ConceptRegistry, MetricConcept


class Graph:
    def __init__(self):
        self.calls = []
        self.periods = ["calendar:2024:FY"]
        self.rows = [{"value": 123, "unit": "loans", "period": self.periods[0]}]

    def query(self, cypher, *, params, database, **kwargs):
        assert kwargs == {"workspace_id": params["workspace_id"], "enforce_workspace_filter": True}
        self.calls.append((cypher, params, database))
        return [{"periods": self.periods}] if "collect(" in cypher else self.rows


def manifest(name="library"):
    from seocho.semantic_layer import ExactEntityResolver

    registry = ConceptRegistry((MetricConcept("loans", "Loans", (), "count"),))
    return OntologyManifest(name, registry, ExactEntityResolver({"North": "site:001"}))


def model(**edits):
    slots = dict(intent="metric_lookup", entity_surface="North", metric_surface="loans",
                 period="calendar 2024", aggregation="none")
    return SimpleNamespace(complete=lambda **kwargs: SimpleNamespace(text=json.dumps(slots | edits)))


def ask(graph, *, workspace="w", choices=None, **edits):
    return semantic_answer("North loans in calendar 2024", llm=model(**edits),
                           graph_store=graph, workspace_id=workspace, database="books",
                           manifests=[manifest()] if choices is None else choices)


def test_no_implicit_registry_or_llm():
    graph = Graph()
    result = semantic_answer("loans", llm=None, graph_store=graph)
    assert result.route == "NARRATIVE" and not graph.calls


def test_scoped_exact_keys_for_probe_and_lookup():
    graph = Graph()
    result = ask(graph)
    assert result.answer == "123 loans (calendar:2024:FY)"
    assert result.hint.ontology_id == "library"
    assert not result.slots.unit and not result.slots.basis and not result.slots.segment
    assert len(graph.calls) == 2
    for query, params, database in graph.calls:
        assert "Company" not in query and "cik" not in query
        assert params["entity_key"] == "site:001"
        assert params["workspace_id"] == "w" and params["ontology_id"] == "library"
        assert database == "books"
        for var in ("e", "r", "o"):
            assert f"{var}._workspace_id" in query and f"{var}._superseded_by" in query
            assert f"{var}.ontology_id" in query
    assert graph.calls[1][1]["period_keys"] == ["calendar:2024:FY"]


@pytest.mark.parametrize("edits", [
    {"entity_surface": "North Inc."}, {"entity_surface": "north"}, {"aggregation": "sum"},
    {"intent": "narrative_lookup"}, {"workspace": " "}, {"metric_surface": "loans outstanding"},
    {"period": "2023 and 2024"}, {"period": "May 2024"},
])
def test_unsupported_or_unscoped_does_not_read(edits):
    graph = Graph()
    result = ask(graph, **edits)
    assert result.answer is None and not graph.calls


def test_tie_has_no_order_dependent_winner():
    graph = Graph()
    choices = [manifest(), manifest("equipment")]
    for order in (choices, choices[::-1]):
        assert ask(graph, choices=order).route == "NARRATIVE"
    assert not graph.calls


def test_no_fiscal_assumption_for_unqualified_year_or_clarification():
    graph = Graph()
    assert ask(graph, period="2024").answer == "123 loans (calendar:2024:FY)"
    graph.periods = ["calendar:2023:Q2"]
    result = ask(graph)
    assert result.route == "CLARIFY"
    msg = clarification_message(result.hint)
    assert "calendar:2023:Q2" in msg and "fiscal" not in msg


@pytest.mark.parametrize("change", [
    {"unit": ""}, {"value": None}, {"value": float("inf")}, {"value": True},
    {"period": "calendar:2022:FY"}, {},
])
def test_ambiguous_or_invalid_results_do_not_produce_answers(change):
    graph = Graph()
    if change:
        graph.rows[0].update(change)
    else:
        graph.rows *= 2
    result = ask(graph)
    assert result.route == "NARRATIVE" and result.answer is None


def test_preserve_small_dollar_amounts_outside_finance():
    graph = Graph()
    graph.rows[0].update(unit="USD", value=7)
    assert ask(graph).answer == "7 USD (calendar:2024:FY)"


def test_local_sdk_and_metadata(monkeypatch):
    from seocho import NodeDef, Ontology, P, Seocho

    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    graph = Graph()
    ontology = Ontology(name="books", nodes={"Entity": NodeDef(properties={"name": P(str)})},
                        relationships={})
    client = Seocho(ontology=ontology, graph_store=graph, llm=model(),
                    workspace_id="w", observation_manifests=[manifest()])
    try:
        client._engine._last_query_metadata = {"cypher": "old"}
        answer = client.ask_response("North loans in calendar 2024", database="books")
        assert answer.response == "123 loans (calendar:2024:FY)"
        assert client.last_query_metadata["semantic_context"]["ontology_id"] == "library"
        assert "cypher" not in client.last_query_metadata
    finally:
        client.close()


def test_legacy_writer_requires_both_flags(monkeypatch):
    from seocho.index.observation_writer import finance_observations_enabled

    monkeypatch.delenv("SEOCHO_SEMANTIC_LAYER", raising=False)
    assert not finance_observations_enabled("finance")
    monkeypatch.setenv("SEOCHO_SEMANTIC_LAYER", "1")
    assert not finance_observations_enabled("default")
    assert not finance_observations_enabled("library")
    assert finance_observations_enabled("finance")
    assert finance_observations_enabled("FIBO")

def test_duplicate_alias_within_one_registry_does_not_pick_last_entry():
    graph = Graph()
    a = MetricConcept("a", "book loans", ("loans",), "count")
    b = MetricConcept("b", "device loans", ("Loans",), "count")
    for order in ((a, b), (b, a)):
        choice = OntologyManifest("library", ConceptRegistry(order), manifest().resolver)
        assert ask(graph, choices=[choice]).route == "NARRATIVE"
    assert not graph.calls
