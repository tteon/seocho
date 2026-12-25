"""Host adapter for tests/seocho/fixtures/semantic/deliveries.sql.

Only the optional adapter knows DataHub. A host review pins a definition to a
role in a specific workspace. The approval of the SQL plan is separate.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from seocho.connectors.auto_ontology import AutoOntologyCatalog
from seocho.memory.agent.types import digest, text
from seocho.semantic_layer.relationships import Registry, Relationship
from seocho.semantic_layer.role_sql import Clarify, Field, Sum
from seocho.semantic_layer.semantic_reports import RoleTerms
from seocho.semantic_layer.verified_sql import Dataset

FACT = "WaybillLedger"
HUB = "HubDirectory"
METRIC = "completed_deliveries"
TERM = "urn:li:glossaryTerm:fleet.Pickup"


@dataclass(frozen=True)
class Definition:
    revision: str
    terms: RoleTerms


def candidate(
    workspace: str, database_id: str, entity: Mapping[str, Any]
) -> Definition:
    """Convert one current, scoped GraphQL entity to a candidate, without granting access."""
    from seocho.connectors.datahub import glossary_term_to_record
    from seocho.datahub_export import datahub_glossary_to_mapping_spec

    if entity.get("urn") != TERM:
        raise Clarify("wrong glossary term")
    record = glossary_term_to_record(entity, known_labels=frozenset({"Pickup"}))
    entries = datahub_glossary_to_mapping_spec([record])["mappings"]
    if (
        len(entries) != 1
        or entries[0]["action"] != "annotate"
        or entries[0]["target"] != "Pickup"
        or not entries[0]["description"]
    ):
        raise Clarify("pickup definition unavailable")
    terms = RoleTerms(("pickup",), ("collection area",))
    revision = digest(
        "fleet", workspace, database_id, TERM, entries[0], terms.path, terms.aliases
    )
    return Definition(revision, terms)


def bind_pickup(
    db: Any,
    workspace: str,
    catalog: AutoOntologyCatalog,
    *,
    database_id: str,
    current: Definition,
    reviewed_revision: str,
) -> Dataset:
    """Use a separately supplied host pin. Never derive it from the incoming request."""
    if text(reviewed_revision) != current.revision:
        raise Clarify("pickup definition needs review")
    pickup = Relationship(
        "pickup", FACT, HUB, (("Tenant", "Tenant"), ("Pickup", "Code")), "routes"
    )
    return Registry(
        workspace_id=workspace,
        dataset_id="fleet",
        database_id=database_id,
        fact=FACT,
        roles=(pickup,),
    ).bind(
        db,
        catalog,
        reviewed_definitions={"pickup": reviewed_revision},
        fields={
            "pickup_region": Field(HUB, "Zone", ("pickup",), "TEXT", "labels"),
            "period": Field(FACT, "Batch", (), "TEXT", "dispatch"),
            "tenant": Field(FACT, "Tenant", (), "CHAR", "dispatch"),
        },
        sums={METRIC: Sum(FACT, ("Tenant", "ParcelNo"), "Qty", "parcels", "dispatch")},
    )
