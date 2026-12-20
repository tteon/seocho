"""Regression tests for the ontology-aware financial-metric lookup.

Locks today's fixes in cypher_builder._financial_metric_lookup /
_metric_anchor_labels:
  - metric/anchor labels derived from the ONTOLOGY (FIBO LegalEntity/Revenue),
    not hardcoded :Company/:FinancialMetric
  - metric_aliases / metric_scope_tokens are SOFT (ORDER BY), never hard WHERE
    filters (a question-stopword token must not eliminate rows)
  - labels are passed as parameters, never string-interpolated (cypher-safety §8)
  - anchor matches by ticker as well as name
No live Neo4j.
"""
from __future__ import annotations

import pytest

from seocho import NodeDef, Ontology, P, RelDef
from seocho.query.cypher_builder import CypherBuilder


def _fibo_ontology() -> Ontology:
    """A FIBO-style graph: LegalEntity reports value-bearing metric subclasses."""
    return Ontology(
        name="fibo_be_ind",
        graph_model="lpg",
        nodes={
            "LegalEntity": NodeDef(properties={"name": P(str, unique=True), "ticker": P(str)}),
            "Revenue": NodeDef(properties={"name": P(str, unique=True), "value": P(str), "period": P(str)}),
            "NetIncome": NodeDef(properties={"name": P(str, unique=True), "value": P(str), "period": P(str)}),
        },
        relationships={
            "REPORTED_METRIC": RelDef(source="LegalEntity", target="Revenue",
                                      description="entity reported a metric"),
        },
    )


def _lookup(builder: CypherBuilder):
    return builder._financial_metric_lookup(
        anchor_entity="JKHY", metric_name="net sales",
        metric_aliases=["sales", "revenue"],
        metric_scope_tokens=["trend", "gross"],   # question-stopword-ish
        years=["2023"], workspace_id="ws1", limit=8,
    )


def test_metric_anchor_labels_derived_from_ontology() -> None:
    metric_labels, anchor_labels = CypherBuilder(_fibo_ontology())._metric_anchor_labels()
    # value-bearing subclasses become metric labels (plus legacy bases)
    assert "Revenue" in metric_labels and "NetIncome" in metric_labels
    assert "FinancialMetric" in metric_labels  # legacy base kept
    # the relationship source becomes an anchor label (plus legacy)
    assert "LegalEntity" in anchor_labels


def test_aliases_and_scope_tokens_are_soft_order_by_not_where() -> None:
    cypher, params = _lookup(CypherBuilder(_fibo_ontology()))
    where_part, _, order_part = cypher.partition("ORDER BY")
    # tokens/aliases must NOT gate the WHERE (they cannot eliminate rows)...
    assert "$metric_aliases" not in where_part
    assert "$metric_scope_tokens" not in where_part
    # ...they only influence ranking
    assert "$metric_aliases" in order_part
    assert "$metric_scope_tokens" in order_part


def test_labels_passed_as_params_not_interpolated() -> None:
    cypher, params = _lookup(CypherBuilder(_fibo_ontology()))
    # labels travel as parameters, never as :Revenue interpolated into the query
    assert "$metric_labels" in cypher and "$anchor_labels" in cypher
    assert ":Revenue" not in cypher and ":LegalEntity" not in cypher
    assert "Revenue" in params["metric_labels"]
    assert "LegalEntity" in params["anchor_labels"]


def test_anchor_matches_ticker_branch() -> None:
    cypher, params = _lookup(CypherBuilder(_fibo_ontology()))
    assert "c.ticker" in cypher
    assert params["anchor"] == "JKHY"
    # period OR year matching present (FY period vs bare year)
    assert "m.period" in cypher


# ---------------------------------------------------------------------------
# _count: ontology-declared endpoints are authoritative for anchor vs counted
# ---------------------------------------------------------------------------

def _carbon_like_ontology() -> Ontology:
    """Distinct endpoint labels: Project -LOCATED_IN-> HostCountry."""
    return Ontology(
        name="carbon_like",
        graph_model="lpg",
        nodes={
            "Project": NodeDef(properties={"registry_id": P(str, unique=True), "name": P(str)}),
            "HostCountry": NodeDef(properties={"country_iso": P(str, unique=True), "name": P(str, index=True)}),
        },
        relationships={
            "LOCATED_IN": RelDef(source="Project", target="HostCountry",
                                 description="project located in country"),
        },
    )


def test_count_filter_entity_anchors_on_declared_target() -> None:
    """Regression: "How many projects are in Vietnam" produced
    (src:HostCountry)-[:LOCATED_IN]->(anchor:Project) with
    anchor.registry_id = 'Vietnam' — declared-direction reversed AND the filter
    equality on the counted label, so the count was always 0. With distinct
    endpoint labels the declaration decides: counted = source, anchor = target,
    regardless of how the plan filled anchor_label/target_label."""
    builder = CypherBuilder(_carbon_like_ontology())
    for anchor_label, target_label in (("HostCountry", "Project"), ("Project", "HostCountry")):
        cypher, params = builder.build(
            intent="count", anchor_entity="Vietnam",
            anchor_label=anchor_label, target_label=target_label,
            relationship_type="LOCATED_IN", workspace_id="ws",
        )
        assert "(src:`Project`)-[r:`LOCATED_IN`]->(anchor:`HostCountry`)" in cypher
        assert "anchor:`Project`" not in cypher
        assert "Vietnam" in list(params.values())


def test_count_same_label_relationship_keeps_in_degree() -> None:
    """FinBench-style Account -TRANSFER-> Account keeps the existing
    anchor-as-arrow-head behaviour (no override for same-label endpoints)."""
    ontology = Ontology(
        name="fin", graph_model="lpg",
        nodes={"Account": NodeDef(properties={"id": P(str, unique=True)})},
        relationships={"TRANSFER": RelDef(source="Account", target="Account")},
    )
    cypher, _ = CypherBuilder(ontology).build(
        intent="count", anchor_entity="42",
        anchor_label="Account", target_label="Account",
        relationship_type="TRANSFER", workspace_id="ws",
    )
    assert "(src:`Account`)-[r:`TRANSFER`]->(anchor:`Account`)" in cypher


@pytest.mark.parametrize("anchor_label,target_label,role,pattern", [
    ("Office", "Employee", "target", "(src:`Employee`)-[r:`LOCATED_IN`]->(anchor:`Office`)"),
    ("Employee", "Office", "target", "(src:`Employee`)-[r:`LOCATED_IN`]->(anchor:`Office`)"),
    ("Employee", "Office", "source", "(anchor:`Employee`)-[r:`LOCATED_IN`]->(src:`Office`)"),
])
def test_count_preserves_concrete_subtypes_on_both_endpoints(
    anchor_label: str, target_label: str, role: str, pattern: str,
) -> None:
    ontology = Ontology(
        name="typed", nodes={
            "Agent": NodeDef(properties={}),
            "Employee": NodeDef(broader=["Agent"], properties={"name": P(str, unique=True)}),
            "Location": NodeDef(properties={}),
            "Office": NodeDef(broader=["Location"], properties={"name": P(str, unique=True)}),
        },
        relationships={"LOCATED_IN": RelDef(source="Agent", target="Location")},
    )
    cypher, _ = CypherBuilder(ontology).build(
        intent="count", anchor_entity="Seoul", workspace_id="ws",
        anchor_label=anchor_label, target_label=target_label,
        relationship_type="LOCATED_IN",
        schema_hints={"anchor_role": role},
    )
    assert pattern in cypher


@pytest.mark.parametrize("domain,phrase", [
    ("Library", "book reviews"), ("Hospital", "employee turnover"),
    ("Depot", "packages delivered"), ("Hospital", "patient visits"),
    ("Hospital", "직원 이직률"), ("Depot", "delivery cost"),
])
def test_metric_routing_respects_domain_and_explicit_intent(domain, phrase):
    builder = CypherBuilder(Ontology(
        name="observations",
        nodes={domain: NodeDef(properties={"name": P(str, unique=True)}),
               "Observation": NodeDef(properties={"value": P(float)})},
        relationships={"HAS_OBSERVATION": RelDef(source=domain, target="Observation")},
    ))
    prompt = builder.intent_extraction_prompt()
    assert "financial_metric" not in prompt and "Company" not in prompt
    for period in ("in 2023", "from 2022 to 2023"):
        question = f"How did {phrase} change {period}?"
        for raw in ("neighbors", "relationship_lookup", "financial_metric_delta", "financial_metric_lookup"):
            normalized = builder.normalize_intent(question, {"intent": raw})
            assert normalized["intent"] == ("relationship_lookup" if raw == "relationship_lookup" else "neighbors")
            assert not normalized["metric_aliases"]
            cypher, params = builder.build(intent=raw, anchor_entity="North", workspace_id="ws")
            assert "metric_labels" not in params and "m.value" not in cypher


@pytest.mark.parametrize("intent,aliases", [
    ("entity_lookup", "n"), ("relationship_lookup", "abr"), ("neighbors", "nmr"),
    ("path", "abnr"), ("financial_metric_lookup", "cmr"), ("financial_metric_delta", "cmr"),
])
def test_scoped_queries_bind_every_alias_and_skip_replaced_rows(intent, aliases):
    from seocho.store.graph import enforce_read_workspace_scope

    cypher, _ = CypherBuilder(_fibo_ontology()).build(
        intent=intent, anchor_entity="North", target_entity="Sales", workspace_id="ws",
    )
    enforce_read_workspace_scope(cypher)
    assert "$workspace_id = ''" not in cypher
    for alias in aliases:
        assert f"{alias}._workspace_id = $workspace_id" in cypher
        assert f"{alias}._superseded_by" in cypher


@pytest.mark.parametrize("intent", ["count", "list_all", "neighbors"])
def test_anchored_and_flat_reads_scope_both_endpoints(intent):
    from seocho.store.graph import enforce_read_workspace_scope

    for rel in ("", "LOCATED_IN"):
        cypher, _ = CypherBuilder(_carbon_like_ontology()).build(
            intent=intent, anchor_label="Project", target_label="HostCountry",
            relationship_type=rel, anchor_entity="North" if rel else "", workspace_id="ws",
        )
        enforce_read_workspace_scope(cypher)
        if rel:
            assert cypher.count("._workspace_id = $workspace_id") >= 3
            assert "r._superseded_by" in cypher


@pytest.mark.parametrize("scope", ["", " ", None, "foreign"])
def test_missing_and_mismatched_bindings_fail_before_bolt(scope):
    from seocho.store.graph import Neo4jGraphStore, WorkspaceScopeViolationError

    with pytest.raises(WorkspaceScopeViolationError):
        object.__new__(Neo4jGraphStore).query(
            "MATCH (n) WHERE n._workspace_id = $workspace_id RETURN n",
            workspace_id="ws", params={"workspace_id": scope}, enforce_workspace_filter=True,
        )


@pytest.mark.parametrize("intent,metric", [
    ("financial_metric_delta", "diluted EPS"),
    ("financial_metric_lookup", "total shareholder return"),
])
def test_explicit_financial_intent_without_aliases(intent, metric):
    builder = CypherBuilder(_fibo_ontology())
    plan = builder.normalize_intent(f"{metric} in 2022 and 2023", {
        "intent": intent, "metric_name": metric, "anchor_entity": "North",
    })
    assert plan["intent"] == intent
    assert plan["years"] == ["2022", "2023"]


def test_indicator_subclasses_and_declared_reporting_edges():
    builder = CypherBuilder(Ontology(
        name="fibo_ind",
        nodes={"LegalEntity": NodeDef(properties={"name": P(str, unique=True)}),
               **{label: NodeDef(properties={"value": P(float)}) for label in
                  ("FinancialMetric", "GrossProfit", "OperatingMargin", "CapitalRatio", "Reading")}},
        relationships={
            "REPORTED_METRIC": RelDef(source="LegalEntity", target="FinancialMetric"),
            "REPORTED_RATIO": RelDef(source="LegalEntity", target="CapitalRatio"),
            "MEASURED": RelDef(source="LegalEntity", target="Reading"),
        },
    ))
    _, params = builder.build(intent="financial_metric_lookup", anchor_entity="North", workspace_id="ws")
    assert {"GrossProfit", "OperatingMargin", "CapitalRatio"} <= set(params["metric_labels"])
    assert set(params["metric_relations"]) == {"REPORTED_METRIC", "REPORTED_RATIO"}
    assert "Reading" not in params["metric_labels"]
