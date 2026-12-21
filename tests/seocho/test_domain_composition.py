"""Offline domain selection, graph shape and vocabulary identity contracts."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from seocho import NodeDef, Ontology, P, RelDef, Seocho
from seocho.cli import main
from seocho.domains import compose_domain, list_modules
from seocho.query.arbiter import CLARIFY, ArbiterHint, make_graph_probe
from seocho.query.semantic_query import clarification_message
from seocho.semantic_layer import ObservationSlots


def test_recommendations_are_scoped_and_do_not_select_modules() -> None:
    result = list_modules("manufacturing", topic="sensors")
    assert [row["name"] for row in result] == ["sosa"]
    assert not result[0]["starter"]
    assert list_modules("library", topic="sensors") == []
    assert list_modules("enterprise")[0]["starter"]
    assert "Sensor" not in compose_domain("manufacturing").ontology.nodes
    assert list_modules("manufacturing", topic="unlisted") == []
    with pytest.raises(ValueError, match="Unknown domain"):
        list_modules("unlisted")


@pytest.mark.parametrize(
    "name, label, bridge",
    [
        ("manufacturing", "PieceOfEquipment", "HAS_PRODUCTION_RECORD"),
        ("library", "Book", "HAS_CATALOG_RECORD"),
        ("enterprise", "Organization", "PRODUCES_RECORD"),
        ("healthcare", "Hospital", "HAS_FACILITY_RECORD"),
    ],
)
def test_profiles_supply_both_model_contexts(
    name: str, label: str, bridge: str
) -> None:
    base = compose_domain(name).ontology
    profile = compose_domain(name, include=["prov"])
    assert profile.ontology.is_valid_label("Activity")
    for render in ("to_extraction_context", "to_query_context"):
        plain = str(getattr(base, render)())
        extended = str(getattr(profile.ontology, render)())
        assert label in plain and bridge not in plain
        assert bridge in extended and "WAS_GENERATED_BY" in extended
        assert "FinancialMetric" not in extended
    assert profile.origins[f"relationship/{bridge}"] == "local"
    assert profile.origins["node/Record"] == "prov"


def test_composition_is_repeatable_and_isolated(tmp_path: Path) -> None:
    a = compose_domain("manufacturing", include=["sosa", "qudt", "sosa"])
    b = compose_domain("manufacturing", include=["qudt", "sosa"])
    assert a.ontology.to_dict() == b.ontology.to_dict()
    assert a.origins == b.origins
    assert len(a.ontology.nodes) == 7 and len(a.ontology.relationships) == 6
    assert a.ontology.nodes["PieceOfEquipment"].same_as == (
        "https://spec.industrialontologies.org/ontology/construct/PieceOfEquipment"
    )
    assert a.ontology.relationships["HAS_SENSOR"].same_as is None
    assert (
        a.ontology.relationships["UNIT"].same_as == "http://qudt.org/schema/qudt/unit"
    )
    assert (
        a.ontology.relationships["MADE_OBSERVATION"].same_as
        == "http://www.w3.org/ns/sosa/madeObservation"
    )
    assert (
        "HAS_QUANTITY_VALUE"
        not in compose_domain("manufacturing", include=["sosa"]).ontology.relationships
    )
    out = tmp_path / "saved.yaml"
    a.ontology.to_yaml(out)
    assert Ontology.load(out).to_dict() == a.ontology.to_dict()
    a.ontology.nodes["Sensor"].properties.clear()
    assert b.ontology.nodes["Sensor"].unique_properties == ["id"]


def test_closed_validation_catches_reversed_sensor_role() -> None:
    document = {
        "nodes": [
            {"id": "p", "properties": {"id": "p"}, "label": "PieceOfEquipment"},
            {"id": "s", "properties": {"id": "s"}, "label": "Sensor"},
        ],
        "relationships": [{"type": "HAS_SENSOR", "source": "p", "target": "s"}],
    }
    assert compose_domain("manufacturing").ontology.validate_extraction(
        document, closed=True
    )
    onto = compose_domain("manufacturing", include=["sosa"]).ontology
    assert not onto.validate_extraction(document, closed=True)
    document["relationships"][0].update(source="s", target="p")
    assert len(onto.validate_extraction(document, closed=True)) == 2


def test_turtle_reuses_endpoint_iris(tmp_path: Path) -> None:
    from rdflib import RDFS, Graph, URIRef

    onto = compose_domain("manufacturing", include=["sosa", "qudt"]).ontology
    graph = Graph().parse(onto.to_ttl(tmp_path / "model.ttl"))
    for edge in onto.relationships.values():
        if edge.same_as:
            prop = URIRef(edge.same_as)
            assert set(graph.objects(prop, RDFS.domain)) == {
                URIRef(onto.nodes[edge.source].same_as)
            }
            assert set(graph.objects(prop, RDFS.range)) == {
                URIRef(onto.nodes[edge.target].same_as)
            }


def _custom(label: str = "Pump", iri: str = "urn:site:pump") -> Ontology:
    return Ontology(
        "plant",
        package_id="site",
        version="2.1.0",
        graph_model="hybrid",
        namespace="urn:site:",
        nodes={label: NodeDef(same_as=iri, properties={"id": P(str, unique=True)})},
    )


def test_custom_import_never_guesses_links_or_mutates_base() -> None:
    base = _custom()
    snapshot = base.to_dict()
    extension = _custom("Line", "urn:site:line")
    draft = compose_domain(
        base,
        include=["sosa"],
        extensions={"line": extension},
        links={"MONITORED_BY": RelDef(source="Pump", target="Sensor")},
    )
    assert "HAS_SENSOR" not in draft.ontology.relationships
    assert (
        draft.ontology.graph_model == "hybrid" and draft.sources["base"] == "site@2.1.0"
    )
    assert draft.origins["node/Line"] == "line"
    draft.ontology.nodes["Pump"].properties.clear()
    assert base.to_dict() == snapshot


def test_rejects_conflicts_and_unresolved_choices() -> None:
    with pytest.raises(ValueError, match="Conflicting node/Sensor"):
        compose_domain(_custom("Sensor"), include=["sosa"])
    with pytest.raises(ValueError, match="Duplicate IRI"):
        compose_domain(
            _custom("Probe", "http://www.w3.org/ns/sosa/Sensor"), include=["sosa"]
        )
    with pytest.raises(ValueError, match="Conflicting relationship"):
        compose_domain(
            "manufacturing",
            include=["sosa"],
            links={"MADE_OBSERVATION": RelDef("Pump", "Sensor")},
        )
    with pytest.raises(ValueError, match="unknown target"):
        compose_domain("library", links={"HAS_ROOM": RelDef("Library", "Room")})
    with pytest.raises(ValueError, match="concrete"):
        compose_domain("library", links={"HAS_ROOM": RelDef()})
    with pytest.raises(ValueError, match="invalid characters"):
        compose_domain("library", links={"A B": RelDef("Library", "Book")})
    with pytest.raises(ValueError, match="Unknown modules"):
        compose_domain("manufacturing", include=["typo"])
    with pytest.raises(ValueError, match="Unknown domain"):
        compose_domain("typo")
    with pytest.raises(TypeError, match="sequence"):
        compose_domain("library", include="prov")


def test_cli_native_extension_receipt_and_no_overwrite(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    assert (
        main(
            [
                "ontology",
                "modules",
                "manufacturing",
                "--topic",
                "measurements",
                "--json",
            ]
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)[0]["name"] == "qudt"
    base, extra, out = [tmp_path / f"{stem}.yaml" for stem in ("site", "line", "out")]
    _custom().to_yaml(base)
    _custom("Line", "urn:site:line").to_yaml(extra)
    args = [
        "ontology",
        "compose",
        "--schema",
        str(base),
        "--extend",
        str(extra),
        "--link",
        "PART_OF",
        "Pump",
        "Line",
        "--include",
        "sosa",
        "--json",
        "--output",
        str(out),
    ]
    assert main(args) == 0
    receipt = json.loads(capsys.readouterr().out)
    assert receipt["ontology"] == Ontology.load(out).to_dict()
    assert receipt["origins"]["relationship/PART_OF"] == "local"
    assert "sosa" in receipt["sources"]
    assert main(["ontology", "check", "--schema", str(out)]) == 0
    output = capsys.readouterr()
    warnings = output.out + output.err
    assert "Class 'Pump' has no definition." in warnings
    assert "FIBO" not in warnings
    original = out.read_bytes()
    assert main(args) == 1
    assert out.read_bytes() == original
    invalid = tmp_path / "invalid.yaml"
    assert (
        main(
            [
                "ontology",
                "compose",
                "library",
                "--include",
                "unknown",
                "--output",
                str(invalid),
            ]
        )
        == 1
    )
    assert not invalid.exists()


def test_probe_without_profile_does_not_read_specialized_graph() -> None:
    class Store:
        called = False

        def query(self, *args: object, **kwargs: object) -> None:
            self.called = True

    store = Store()
    slots = ObservationSlots(
        entity_cik="id", concept_id="temperature", period_keys=("2026",)
    )
    assert not make_graph_probe(store, workspace_id="demo")(slots).entity_has_concept
    assert not store.called
    assert (
        clarification_message(ArbiterHint(route=CLARIFY, missing_slots=("period",)))
        == "Which period?"
    )


def test_review_disconnected_groups_and_link_explicitly(
    capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_exporter(*args: object) -> None:
        pytest.fail("offline composition initialized tracing")

    monkeypatch.setattr("seocho.cli._configure_tracing", unexpected_exporter)
    args = ["ontology", "compose", "manufacturing", "--include", "qudt", "--json"]
    assert main(args) == 0
    captured = capsys.readouterr()
    assert "disconnected" in captured.err and "--link" in captured.err
    assert json.loads(captured.out)["components"] == [
        ["ManufacturingProcess", "MaterialProduct", "PieceOfEquipment"],
        ["QuantityValue", "Unit"],
    ]
    for extra in (
        ["--include", "sosa"],
        ["--link", "HAS_SIZE", "MaterialProduct", "QuantityValue"],
    ):
        assert main([*args, *extra]) == 0
        captured = capsys.readouterr()
        assert "disconnected" not in captured.err
        assert len(json.loads(captured.out)["components"]) == 1


def test_cli_accepts_native_jsonld_and_rejects_empty_inputs(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    source = tmp_path / "site.jsonld"
    _custom().to_jsonld(source)
    args = ["ontology", "compose", "--schema", str(source), "--json"]
    assert main(args) == 0
    assert json.loads(capsys.readouterr().out)["ontology"] == _custom().to_dict()
    source.write_text('{"@graph": []}')
    assert main(args) == 1
    with pytest.raises(ValueError, match="invalid characters"):
        base = _custom()
        base.nodes["Pump"].properties["bad property"] = P(str)
        compose_domain(base)


def test_roundtrip_all_recommended_module_subsets(tmp_path: Path) -> None:
    from itertools import combinations

    count = 0
    for domain in ("manufacturing", "healthcare", "library", "enterprise"):
        options = [row["name"] for row in list_modules(domain) if not row["starter"]]
        for size in range(len(options) + 1):
            for included in combinations(options, size):
                draft = compose_domain(domain, include=included)
                onto = draft.ontology
                assert not onto.validate()
                path = tmp_path / f"model-{count}.yaml"
                onto.to_yaml(path)
                assert Ontology.load(path).to_dict() == onto.to_dict()
                client = Seocho(ontology=onto)
                try:
                    for candidate in (
                        client.prompt_context_from_ontology().ontology_candidate,
                        client.approved_artifacts_from_ontology().ontology_candidate,
                    ):
                        assert {c.name for c in candidate.classes} == set(onto.nodes)
                        assert {
                            (r.type, r.source, r.target)
                            for r in candidate.relationships
                        } == {
                            (key, rel.source, rel.target)
                            for key, rel in onto.relationships.items()
                        }
                finally:
                    client.close()
                assert (
                    Ontology.from_jsonld_dict(onto.to_jsonld()).to_dict()
                    == onto.to_dict()
                )
                assert sorted(n for group in draft.components for n in group) == sorted(
                    onto.nodes
                )
                count += 1
    assert count == 60


def test_extend_saved_draft_with_explicit_modules(tmp_path: Path) -> None:
    original = compose_domain("manufacturing", include=["sosa"]).ontology
    path = tmp_path / "factory.yaml"
    original.to_yaml(path)
    saved = Ontology.load(path)
    extended = compose_domain(saved, include=["iof", "sosa", "qudt"])
    assert (
        extended.ontology.to_dict()
        == compose_domain("manufacturing", include=["sosa", "qudt"]).ontology.to_dict()
    )
    saved.nodes["Sensor"].properties["id"].required = True
    with pytest.raises(ValueError, match="Conflicting node/Sensor"):
        compose_domain(saved, include=["sosa"])


def test_extended_schema_keeps_identity_and_role_constraints() -> None:
    site = _custom()
    pump = site.nodes["Pump"]
    pump.identity_keys = ["id", "state"]
    pump.cross_source_unique = True
    pump.properties["state"] = P(str, enum=["running", "idle"])
    pump.properties["hours"] = P(float, value_range=(0, 24))
    model = compose_domain(
        site,
        include=["sosa"],
        links={
            "MONITORED_BY": RelDef(
                "Pump",
                "Sensor",
                source_role="asset",
                target_role="monitor",
                source_phrases=["monitored by"],
                target_phrases=["monitors"],
                degree_hint={"max": 3},
            )
        },
    ).ontology
    assert Ontology.from_jsonld_dict(model.to_jsonld()).to_dict() == model.to_dict()


@pytest.mark.parametrize("keys", [["id", "absent"], ["id", "id"]])
def test_extension_rejects_incomplete_or_duplicate_identity(keys: list[str]) -> None:
    site = _custom()
    site.nodes["Pump"].identity_keys = keys
    with pytest.raises(ValueError, match="Invalid identity keys"):
        compose_domain(site, include=["sosa"])
