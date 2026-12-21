"""Check trusted local bundle snapshots and return compact SHACL evidence."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

from .rdf_governance import verify_rdf_ontology_bundle


_DATA_BASE = "https://seocho.invalid/input/"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Snapshot:
    bundle_sha256: str
    turtle_sha256: str
    package_id: str
    version: str
    shapes: bytes
    source: dict[str, Any]

    @classmethod
    def read(cls, root: Path) -> Snapshot:
        manifest = verify_rdf_ontology_bundle(root)
        if manifest.get("schema_version") != "seocho.rdf_ontology_bundle.v1":
            raise ValueError("unsupported bundle")

        def read_verified(name: str) -> bytes:
            data = (root / name).read_bytes()
            if sha(data) != manifest["files"][name]:
                raise ValueError("bundle changed")
            return data

        # Manifest annotations sit outside the aggregate digest.
        source = json.loads(read_verified("ontology.jsonld"))
        package, revision = source["packageId"], source["version"]
        if not all(isinstance(x, str) and x.strip() for x in (package, revision)):
            raise ValueError("invalid identity")
        return cls(
            manifest["bundle_sha256"],
            manifest["files"]["ontology.ttl"],
            package,
            revision,
            read_verified("shapes.ttl"),
            source,
        )

    def identity(self) -> dict[str, str]:
        return dict(
            package_id=self.package_id,
            version=self.version,
            bundle_sha256=self.bundle_sha256,
            turtle_sha256=self.turtle_sha256,
        )

    def targets(self) -> Any:
        from rdflib import Graph, URIRef
        from rdflib.namespace import SH
        from .core import Ontology

        graph = Graph().parse(data=self.shapes, format="turtle")
        ns = Ontology.JSONLD_CONTEXT["seocho"]
        # Reject old bundles even when the graph also has a covered native node.
        for name, node in self.source["nodes"].items():
            targets = set(graph.objects(URIRef(ns + name + "Shape"), SH.targetClass))
            for iri in (ns + name, node.get("sameAs") or ns + name):
                if URIRef(iri) not in targets:
                    raise ValueError("incomplete class targets")
        return graph


def validation_policy() -> dict[str, str]:
    return dict(
        policy="seocho.agent.shacl.v1",
        format="turtle",
        base_iri=_DATA_BASE,
        inference="rdfs",
        **{k: version(k) for k in ("pyshacl", "rdflib", "owlrl")},
    )


def check(snapshot: Snapshot, data: bytes) -> dict[str, Any]:
    """Count directly typed and declared subclass targets before RDFS inference."""
    from pyshacl import validate
    from rdflib import RDF, RDFS, Graph
    from rdflib.namespace import SH

    shapes = snapshot.targets()
    graph = Graph().parse(data=data, format="turtle", publicID=_DATA_BASE)
    classes = set(shapes.objects(None, SH.targetClass))
    for target in list(classes):
        classes.update(graph.transitive_subjects(RDFS.subClassOf, target))
    nodes = {
        subject for subject, kind in graph.subject_objects(RDF.type) if kind in classes
    }
    # A valid subject must not mask an uncovered one. Subclass declarations
    # alone are vocabulary metadata, not observations in the submitted batch.
    other = {s for s, p in graph.subject_predicates() if p != RDFS.subClassOf} - nodes
    if not nodes:
        return dict(status="vacuous", typed_nodes=0, untargeted_subjects=len(other))
    if other:
        return dict(
            status="partial", typed_nodes=len(nodes), untargeted_subjects=len(other)
        )
    conforms, report, _ = validate(graph, shacl_graph=shapes, inference="rdfs")
    if not isinstance(report, Graph):
        raise ValueError("no SHACL report")
    # Never return focus identifiers, submitted literals or validator diagnostics.
    paths = sorted({str(p) for p in report.objects(None, SH.resultPath)})
    return dict(
        status="conforms" if conforms else "violations",
        typed_nodes=len(nodes),
        untargeted_subjects=0,
        violations=len(set(report.subjects(RDF.type, SH.ValidationResult))),
        paths=paths[:12],
        more_paths=len(paths) > 12,
    )
