"""Exercise the SDK at its model and Cypher boundaries with synthetic data."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from seocho import NodeDef, Ontology, P
from seocho.evaluation import AnswerCase, evaluate_answer_accuracy
from seocho.index.extraction_engine import CanonicalExtractionEngine
from seocho.query.constraints import SemanticConstraintSliceBuilder
from seocho.query.semantic_agents import LPGAgent
from seocho.query.profile_packages import select_semantic_profile_package

ROOT = Path(__file__).resolve().parents[2]


class Recorder:
    model = "offline"

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def complete(self, *, system: str, **kwargs: object) -> SimpleNamespace:
        self.prompts.append(system)
        data = {
            "nodes": [],
            "relationships": [],
            "facts": [],
            "answer": "",
            "correct": False,
        }
        return SimpleNamespace(json=lambda: data, text=json.dumps(data))


def assert_neutral(prompt: str) -> None:
    for token in (
        "financial",
        "fibo",
        "revenue",
        "legalentity",
        "netincome",
        "10-k",
        "shareholder",
    ):
        assert token not in prompt.lower()


@pytest.mark.parametrize("name,label", [("library", "Book"), ("helpdesk", "Ticket")])
def test_default_model_inputs(name: str, label: str) -> None:
    onto = Ontology(name, nodes={label: NodeDef(properties={"name": P(str)})})
    llm = Recorder()
    for prompt in (None, {"system": "{{entity_types}} {{ontology_guidance}}"}):
        engine = CanonicalExtractionEngine(
            ontology=onto, llm=llm, custom_prompts=prompt
        )
        for category in ("general", "Risk", "Legal", "Governance"):
            engine.extract("One record", category=category)
            assert label in llm.prompts[-1]
            assert_neutral(llm.prompts[-1])
    for system in llm.prompts:
        assert_neutral(system)
    llm.prompts.clear()
    report = evaluate_answer_accuracy(
        llm, onto, [AnswerCase("Which record?", "A")], workers=1
    )
    assert report.errors == 0 and len(llm.prompts) == 2
    assert_neutral(llm.prompts[-2])


@pytest.mark.parametrize("declaration", [None, "library", "baseline", "fibo"])
def test_database_name_never_expands_the_requested_relation(
    tmp_path: Path, declaration: str | None
) -> None:
    plans = []
    for db in ("library", "finance", "kgfibo", "neo4j"):
        target = {"graph_id": db, "database": db}
        if declaration:
            target["ontology_id"] = declaration
        builder = SemanticConstraintSliceBuilder(
            graph_targets=[target], artifact_base_dir=str(tmp_path)
        )
        constraints = builder.build_for_database(db, workspace_id="catalog")
        constraints["allowed_relationship_types"] = ["OWNS", "CURATES"]
        plan = LPGAgent(connector=None)._build_plan(
            question="Who curates Maps?",
            semantic_context={},
            anchor_match={"database": db, "node_id": "1", "labels": ["Collection"]},
            intent={
                "intent_id": "relationship_lookup",
                "required_relations": ["CURATES"],
            },
            constraint_slice=constraints,
            strategy="strict",
        )
        assert plan.relation_types == ("CURATES",)
        plans.append((plan.query, plan.profile_id))
    assert len(set(plans)) == 1


def test_unregistered_database_cannot_select_specialist(tmp_path: Path) -> None:
    builder = SemanticConstraintSliceBuilder(artifact_base_dir=str(tmp_path))
    constraints = builder.build_for_database("finance", workspace_id="catalog")
    assert (
        select_semantic_profile_package(
            intent_id="relationship_lookup", constraint_slice=constraints
        )
        is None
    )


def test_default_configuration() -> None:
    for relative in (
        "schemas/baseline.yaml",
        "prompts/default.yaml",
        "ingestion/schema/baseline.yaml",
        "ingestion/config.yaml",
        "graphs/default.yaml",
    ):
        assert_neutral((ROOT / "extraction/conf" / relative).read_text())


def test_generated_anchor_uses_the_unique_named_label(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from seocho.query.hybrid_planner import HybridQueryPlanner

    calls = []

    async def capture(**kwargs: object) -> None:
        calls.append(kwargs)
        raise ValueError("end of fixture")

    monkeypatch.setattr("seocho.query.text2cypher.generate_validated_cypher", capture)
    onto = Ontology(
        "library",
        nodes={
            label: NodeDef(properties={"number": P(int, unique=True)})
            for label in ("Book", "Shelf")
        },
    )
    planner = HybridQueryPlanner(
        ontology=onto, workspace_id="archive", llm=None, explain=object()
    )
    planner._plan_generated("What is on shelf 12?")
    planner._plan_generated("Is book 5 on shelf 12?")
    assert calls[0]["params"]["anchor_value"] == 12
    assert "Shelf.number" in calls[0]["schema"]["__anchor__"][0]
    assert "anchor_value" not in calls[1]["params"]
    assert "__anchor__" not in calls[1]["schema"]


def test_numeric_anchor_is_complete_and_unambiguous() -> None:
    from seocho.query.cypher_builder import CypherBuilder

    node = NodeDef(properties={"serial": P(int, unique=True), "area": P(str)})
    model = Ontology("site", nodes={"Pump": node})
    for ontology in (model, Ontology.from_dict(model.to_dict())):
        builder = CypherBuilder(ontology)
        assert builder.identity_candidates("Pump #12.", "Pump") == [("serial", 12)]
        for text in ("heatpump 12", "Pump 12.5", "Pump 12B", "Pump 1,200"):
            assert builder.identity_candidates(text, "Pump") == []
    node.identity_keys = ["serial", "area"]
    assert CypherBuilder(model).identity_candidates("Pump 12", "Pump") == []
