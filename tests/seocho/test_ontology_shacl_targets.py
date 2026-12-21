"""Check the RDF classes targeted by the offline SHACL artifacts."""

from __future__ import annotations

from pathlib import Path

import pytest
from pyshacl import validate
from rdflib import OWL, RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import SH

from seocho.domains import compose_domain
from seocho.ontology import (
    NodeDef,
    Ontology,
    RdfOntologyBundle,
    build_ontology_governance_report,
    build_rdf_ontology_bundle,
)

SEOCHO = Namespace("https://seocho.dev/ontology/")
SOSA = Namespace("http://www.w3.org/ns/sosa/")
PLANT_CLASSES = (
    "ManufacturingProcess",
    "MaterialProduct",
    "PieceOfEquipment",
    "Sensor",
    "Observation",
    "QuantityValue",
    "Unit",
)


@pytest.fixture(scope="module")
def plant(tmp_path_factory: pytest.TempPathFactory) -> RdfOntologyBundle:
    ontology = compose_domain("manufacturing", include=["sosa", "qudt"]).ontology
    return build_rdf_ontology_bundle(ontology, tmp_path_factory.mktemp("plant"))


@pytest.mark.parametrize("label", PLANT_CLASSES)
@pytest.mark.parametrize("external", [False, True], ids=["native", "external"])
@pytest.mark.parametrize("has_id", [False, True], ids=["missing-id", "with-id"])
def test_plant_id_constraint(
    plant: RdfOntologyBundle, label: str, external: bool, has_id: bool
) -> None:
    target = SEOCHO[label]
    if external:
        # Use the class IRI the consumer actually sees in ontology.ttl.
        graph = Graph().parse(plant.turtle_path)
        target = graph.value(predicate=RDFS.label, object=Literal(label), any=False)
        assert isinstance(target, URIRef)
        assert (target, RDF.type, OWL.Class) in graph
        assert target != SEOCHO[label]

    data = Graph()
    subject = URIRef("urn:plant:P7")
    data.add((subject, RDF.type, target))
    if has_id:
        data.add((subject, SEOCHO.id, Literal("P7")))
    conforms, report, _ = validate(
        data, shacl_graph=Graph().parse(plant.shacl_path), inference="rdfs"
    )
    assert conforms is has_id
    if not has_id:
        assert list(report.objects(None, SH.resultPath)) == [SEOCHO.id]
        assert list(report.objects(None, SH.sourceConstraintComponent)) == [
            SH.MinCountConstraintComponent
        ]


def test_mixed_graph_reports_each_invalid_instance_once(
    plant: RdfOntologyBundle,
) -> None:
    data = Graph().parse(
        data="""
            @prefix seocho: <https://seocho.dev/ontology/> .
            @prefix sosa: <http://www.w3.org/ns/sosa/> .
            <urn:good> a seocho:Sensor ; seocho:id "S7" .
            <urn:bad> a sosa:Sensor .
            <urn:both> a seocho:Sensor, sosa:Sensor .
            <urn:other> a <urn:unrelated:Sensor> .
        """,
        format="turtle",
    )
    conforms, report, _ = validate(data, shacl_graph=Graph().parse(plant.shacl_path))
    assert not conforms
    assert sorted(report.objects(None, SH.focusNode)) == [
        URIRef("urn:bad"),
        URIRef("urn:both"),
    ]


def test_governance_and_bundle_share_targets_without_changing_native_shapes(
    tmp_path: Path,
) -> None:
    ontology = Ontology(
        "site",
        nodes={
            "Probe": NodeDef(same_as=str(SOSA.Sensor)),
            "Pump": NodeDef(),
            "Line": NodeDef(same_as=str(SEOCHO.Line)),
            "Team": NodeDef(same_as="schema:Organization"),
        },
    )
    bundle = build_rdf_ontology_bundle(ontology, tmp_path / "site")
    report = build_ontology_governance_report(
        bundle.jsonld_path, include_owl_inspection=False
    )
    export = report.shacl_export
    assert export["document"] == Ontology.from_jsonld(bundle.jsonld_path).to_shacl()
    assert [shape["targetClass"] for shape in export["document"]["shapes"]] == [
        f"seocho:{label}" for label in sorted(ontology.nodes)
    ]
    graph = Graph().parse(data=export["turtle"], format="turtle")
    assert graph.isomorphic(Graph().parse(bundle.shacl_path))
    assert set(graph.objects(SEOCHO.ProbeShape, SH.targetClass)) == {
        SEOCHO.Probe,
        SOSA.Sensor,
    }
    assert set(graph.objects(SEOCHO.PumpShape, SH.targetClass)) == {SEOCHO.Pump}
    assert set(graph.objects(SEOCHO.LineShape, SH.targetClass)) == {SEOCHO.Line}
    assert (URIRef("schema:Organization"), RDF.type, OWL.Class) in Graph().parse(
        bundle.turtle_path
    )
    assert set(graph.objects(SEOCHO.TeamShape, SH.targetClass)) == {
        SEOCHO.Team,
        URIRef("schema:Organization"),
    }


@pytest.mark.parametrize(
    "iri", ["relative", "urn:test:bad\niri", "urn:x>,<urn:y", r"urn:x\u003e"]
)
def test_unsafe_class_iri_is_rejected(tmp_path: Path, iri: str) -> None:
    ontology = Ontology("site", nodes={"Probe": NodeDef(same_as=iri)})
    with pytest.raises(ValueError, match="Probe"):
        build_rdf_ontology_bundle(ontology, tmp_path / "site")


def test_subclass_blank_node_and_nearby_iri(plant: RdfOntologyBundle) -> None:
    from rdflib import BNode

    data = Graph()
    probe = BNode()
    data.add((probe, RDF.type, URIRef("urn:site:Probe")))
    data.add((URIRef("urn:site:Probe"), RDFS.subClassOf, SOSA.Sensor))
    data.add((URIRef("urn:other"), RDF.type, URIRef("http://www.w3.org/ns/sosa#Sensor")))
    conforms, report, _ = validate(
        data, shacl_graph=Graph().parse(plant.shacl_path), inference="rdfs"
    )
    assert not conforms
    assert list(report.objects(None, SH.focusNode)) == [probe]
