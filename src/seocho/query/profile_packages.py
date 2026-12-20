from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from ..domains import filings


@dataclass(frozen=True)
class SemanticProfilePackage:
    profile_id: str
    ontology_ids: tuple[str, ...]
    intent_id: str
    query_kind: str
    relation_priority: tuple[str, ...]
    notes: str = ""


_PACKAGES: tuple[SemanticProfilePackage, ...] = (
    SemanticProfilePackage(
        profile_id="baseline.relationship.v1",
        ontology_ids=("baseline", "kgnormal", "neo4j"),
        intent_id="relationship_lookup",
        query_kind="relationship_lookup",
        relation_priority=("RELATES_TO", "USES", "WORKS_WITH", "OWNS"),
        notes="Deterministic relationship lookup for baseline graphs.",
    ),
    SemanticProfilePackage(
        profile_id="baseline.responsibility.v1",
        ontology_ids=("baseline", "kgnormal", "neo4j"),
        intent_id="responsibility_lookup",
        query_kind="responsibility_lookup",
        relation_priority=("MANAGES", "OPERATES", "LEADS", "OWNS"),
        notes="Deterministic responsibility lookup for baseline graphs.",
    ),
    *filings.query_profiles(SemanticProfilePackage),
)


def select_semantic_profile_package(
    *,
    intent_id: str,
    constraint_slice: Dict[str, Any],
) -> Optional[SemanticProfilePackage]:
    normalized_intent = str(intent_id or "").strip()
    # Storage names may be arbitrary tenant aliases. Only the declared
    # ontology can choose a semantic profile.
    ontology_id = str(constraint_slice.get("ontology_id") or "").strip().lower()
    for package in _PACKAGES:
        if package.intent_id != normalized_intent:
            continue
        if ontology_id in package.ontology_ids:
            return package
    return None


def apply_profile_relation_priority(
    *,
    package: Optional[SemanticProfilePackage],
    relation_types: Sequence[str],
    constraint_slice: Dict[str, Any],
) -> List[str]:
    if package is None:
        return list(relation_types)
    allowed = {
        str(item).strip()
        for item in constraint_slice.get("allowed_relationship_types", [])
        if str(item).strip()
    }
    # Priority orders existing candidates. Adding every permitted type here
    # can change the meaning of a fully specified relationship question.
    candidates = [rel for rel in relation_types if not allowed or rel in allowed]
    rank = {rel: i for i, rel in enumerate(package.relation_priority)}
    return sorted(candidates, key=lambda rel: rank.get(rel, len(rank)))
