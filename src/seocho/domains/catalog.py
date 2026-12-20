"""Small, offline application profiles. Source IRIs identify reused terms only."""

from __future__ import annotations

from dataclasses import dataclass

from ..ontology import NodeDef, Ontology, P, RelDef


@dataclass(frozen=True)
class Vocabulary:
    title: str
    source: str
    topics: tuple[str, ...]
    namespace: str
    # Local label, upstream term, application description.
    classes: tuple[tuple[str, str, str], ...]
    # Local type, upstream term (empty for local edges), endpoints and usage.
    edges: tuple[tuple[str, str, str, str, str], ...]

    def project(self, name: str) -> Ontology:
        nodes = {}
        for label, term, description in self.classes:
            props = {"id": P(str, unique=True), "name": P(str)}
            if label == "QuantityValue":
                props["value"] = P(float, description="Magnitude in the linked unit")
            nodes[label] = NodeDef(
                description=description, same_as=self.namespace + term, properties=props
            )
        return Ontology(
            name,
            description=self.title,
            nodes=nodes,
            relationships={
                key: RelDef(
                    source=source,
                    target=target,
                    description=description,
                    same_as=self.namespace + term if term else None,
                )
                for key, term, source, target, description in self.edges
            },
        )


CATALOG = {
    "iof": Vocabulary(
        "IOF Core (202603)",
        "https://github.com/iofoundry/ontology/blob/Release_202603/core/Core.rdf",
        ("processes", "products", "equipment"),
        "https://spec.industrialontologies.org/ontology/construct/",
        (
            (
                "ManufacturingProcess",
                "ManufacturingProcess",
                "Process that produces a physical product",
            ),
            ("MaterialProduct", "MaterialProduct", "Physical product of a process"),
            ("PieceOfEquipment", "PieceOfEquipment", "Equipment used in production"),
        ),
        (
            (
                "HAS_SPECIFIED_OUTPUT",
                "hasSpecifiedOutput",
                "ManufacturingProcess",
                "MaterialProduct",
                "Identifies an intended product of this process.",
            ),
            (
                "USES_EQUIPMENT",
                "",
                "ManufacturingProcess",
                "PieceOfEquipment",
                "Records the equipment used to perform this process.",
            ),
        ),
    ),
    "sosa": Vocabulary(
        "W3C SOSA",
        "https://www.w3.org/TR/vocab-ssn/",
        ("sensors", "observations"),
        "http://www.w3.org/ns/sosa/",
        (
            ("Sensor", "Sensor", "Device or agent making observations"),
            ("Observation", "Observation", "Act of observing a property"),
        ),
        (
            (
                "MADE_OBSERVATION",
                "madeObservation",
                "Sensor",
                "Observation",
                "Links the observing sensor to an observation it made.",
            ),
        ),
    ),
    "qudt": Vocabulary(
        "QUDT",
        "https://qudt.org/doc/2024/09/DOC_SCHEMA-QUDT-v2.1.html",
        ("measurements", "units"),
        "http://qudt.org/schema/qudt/",
        (
            ("QuantityValue", "QuantityValue", "Numerical result expressed in a unit"),
            ("Unit", "Unit", "Unit of measurement"),
        ),
        (
            (
                "UNIT",
                "unit",
                "QuantityValue",
                "Unit",
                "Identifies the unit in which the magnitude is expressed.",
            ),
        ),
    ),
    "time": Vocabulary(
        "OWL-Time",
        "https://www.w3.org/TR/owl-time/",
        ("time", "scheduling"),
        "http://www.w3.org/2006/time#",
        (
            ("Interval", "Interval", "Period of time"),
            ("Instant", "Instant", "Point in time"),
        ),
        (
            (
                "HAS_BEGINNING",
                "hasBeginning",
                "Interval",
                "Instant",
                "Marks the start of a time interval.",
            ),
        ),
    ),
    "prov": Vocabulary(
        "PROV-O",
        "https://www.w3.org/TR/prov-o/",
        ("provenance", "audit"),
        "http://www.w3.org/ns/prov#",
        (
            ("Record", "Entity", "Evidence record"),
            ("Activity", "Activity", "Activity producing evidence"),
        ),
        (
            (
                "WAS_GENERATED_BY",
                "wasGeneratedBy",
                "Record",
                "Activity",
                "Identifies the activity that produced the record.",
            ),
        ),
    ),
    "org": Vocabulary(
        "W3C ORG",
        "https://www.w3.org/TR/vocab-org/",
        ("organizations", "teams"),
        "http://www.w3.org/ns/org#",
        (
            ("Organization", "Organization", "Organization with a common purpose"),
            (
                "OrganizationalUnit",
                "OrganizationalUnit",
                "Team or unit of an organization",
            ),
        ),
        (
            (
                "HAS_UNIT",
                "hasUnit",
                "Organization",
                "OrganizationalUnit",
                "Identifies a unit within the organization.",
            ),
        ),
    ),
    "schema-health": Vocabulary(
        "Schema.org care facilities",
        "https://schema.org/MedicalOrganization",
        ("facilities", "departments"),
        "https://schema.org/",
        (
            ("Hospital", "Hospital", "Hospital facility"),
            (
                "MedicalOrganization",
                "MedicalOrganization",
                "Organization providing care",
            ),
        ),
        (
            (
                "HAS_DEPARTMENT",
                "department",
                "Hospital",
                "MedicalOrganization",
                "Identifies a department providing care within the hospital.",
            ),
        ),
    ),
    "schema-library": Vocabulary(
        "Schema.org library catalog",
        "https://schema.org/Book",
        ("libraries", "books", "authors"),
        "https://schema.org/",
        (
            ("Library", "Library", "Library holding a collection"),
            ("Book", "Book", "Book in a collection"),
            ("Person", "Person", "Individual author"),
        ),
        (
            ("HOLDS", "", "Library", "Book", "Records a book held in this library."),
            (
                "HAS_AUTHOR",
                "author",
                "Book",
                "Person",
                "Identifies a person who wrote this book.",
            ),
        ),
    ),
}

# First module supplies the starter. Other entries are recommendations, never dependencies.
DOMAINS = {
    "manufacturing": ("iof", "sosa", "qudt", "time", "prov", "org"),
    "healthcare": ("schema-health", "org", "time", "prov", "sosa"),
    "enterprise": ("org", "prov", "time"),
    "library": ("schema-library", "prov", "org", "time"),
}

# SEOCHO application links. Both named modules must have been selected together.
BRIDGES = {
    ("iof", "sosa"): (
        "HAS_SENSOR",
        "PieceOfEquipment",
        "Sensor",
        "Identifies a sensor installed on the equipment.",
    ),
    ("sosa", "qudt"): (
        "HAS_QUANTITY_VALUE",
        "Observation",
        "QuantityValue",
        "Records the measured result of this observation.",
    ),
    ("iof", "time"): (
        "RUNS_DURING",
        "ManufacturingProcess",
        "Interval",
        "Records when the manufacturing process runs.",
    ),
    ("iof", "org"): (
        "OPERATED_BY",
        "PieceOfEquipment",
        "Organization",
        "Identifies the organization operating the equipment.",
    ),
    ("iof", "prov"): (
        "HAS_PRODUCTION_RECORD",
        "ManufacturingProcess",
        "Record",
        "Connects the process to its production log.",
    ),
    ("schema-health", "org"): (
        "RUN_BY",
        "Hospital",
        "Organization",
        "Identifies the organization running the hospital.",
    ),
    ("schema-health", "time"): (
        "OPEN_DURING",
        "Hospital",
        "Interval",
        "Records when this facility is open.",
    ),
    ("schema-health", "prov"): (
        "HAS_FACILITY_RECORD",
        "Hospital",
        "Record",
        "Connects the hospital to a facility record.",
    ),
    ("schema-health", "sosa"): (
        "INSTALLED_SENSOR",
        "Hospital",
        "Sensor",
        "Identifies a sensor installed at this facility.",
    ),
    ("schema-library", "prov"): (
        "HAS_CATALOG_RECORD",
        "Book",
        "Record",
        "Identifies a catalog entry for this book.",
    ),
    ("schema-library", "org"): (
        "MANAGED_BY",
        "Library",
        "Organization",
        "Identifies the organization managing this library.",
    ),
    ("schema-library", "time"): (
        "AVAILABLE_DURING",
        "Book",
        "Interval",
        "Records when this book is available.",
    ),
    ("org", "prov"): (
        "PRODUCES_RECORD",
        "OrganizationalUnit",
        "Record",
        "Identifies a record produced by the unit.",
    ),
    ("org", "time"): (
        "ACTIVE_DURING",
        "OrganizationalUnit",
        "Interval",
        "Records the period when the unit is active.",
    ),
}
