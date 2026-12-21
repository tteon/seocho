"""Ontology arbiter — neutral measure→hint routing (ADR-0103, slice S5).

The arbiter is the only component that sees BOTH whether the question resolved
to closed-vocab slots (which the compiler can't) AND whether the graph actually
holds the corresponding observation (which the decomposer can't). It MEASURES
those and emits a routing HINT; it does NOT decide — the planner consults the
hint just before choosing a path. Read-only, no synthesis LLM, no reasoning
(honors the "reasoning off the hot path" guardrail): at most one cheap bounded
graph probe.

This is what turns a silent empty structured result into an explicit,
observable route — the mechanism that would have caught the real-MD&A 0.00 case
(concept resolves but no Observation exists for that (cik,concept,period) →
NARRATIVE/CLARIFY instead of an empty answer dressed as correct).

The selected manifest determines which graph layout to probe.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Optional, Sequence, Tuple

from ..semantic_layer import ObservationSlots
from ..semantic_layer.concepts import ConceptRegistry
from ..semantic_layer.compile import compile_domain_observation
from ..semantic_layer.identity import EntityResolver, ExactEntityResolver
from .ontology_grounding import ground

# Route hints (the planner is the decider; these are signals).
STRUCTURED = "STRUCTURED"   # slots resolve + graph holds the observation → exact-key compile
NARRATIVE = "NARRATIVE"     # qualitative / OOV / graph lacks the fact → chunk/narrative path
CLARIFY = "CLARIFY"         # resolvable but a slot (period) is missing/absent → ask
FAIL = "FAIL"               # nothing usable (decomposition failed)


@dataclass(frozen=True, slots=True)
class GraphProbe:
    """Cheap, bounded read result: does the graph hold this (cik, concept)?"""
    entity_has_concept: bool
    available_periods: Tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ArbiterHint:
    route: str
    ontology_id: str = ""
    concept_id: str = ""
    entity_key: str = ""
    period_keys: Tuple[str, ...] = ()
    missing_slots: Tuple[str, ...] = ()
    graph_has_data: bool = False
    available_periods: Tuple[str, ...] = ()
    confidence: Dict[str, Any] = field(default_factory=dict)
    rationale: str = ""

    def to_span(self) -> Dict[str, Any]:
        """Flat attributes for a tracing span (observability of the route)."""
        return {
            "arbiter.route": self.route,
            "arbiter.ontology_id": self.ontology_id,
            "arbiter.concept_id": self.concept_id,
            "arbiter.entity_key": self.entity_key,
            "arbiter.graph_has_data": self.graph_has_data,
            "arbiter.missing_slots": ",".join(self.missing_slots),
            "arbiter.rationale": self.rationale,
        }


def make_graph_probe(graph_store: Any, database: str = "neo4j",
                     workspace_id: str = "", *, ontology_id: str = "") -> Callable[[ObservationSlots], GraphProbe]:
    """Build a probe_fn that reads DISTINCT period_keys for (cik, concept).

    One bounded, read-only query — no traversal beyond the entity's
    observations of the requested concept. Returns an empty probe on any error
    (the arbiter then treats it as "graph lacks data").
    """
    def probe(slots: ObservationSlots) -> GraphProbe:
        if not (ontology_id.strip() and slots.entity_cik and slots.concept_id):
            return GraphProbe(entity_has_concept=False)
        try:
            if ontology_id == "finance":
                query = ("MATCH (c:Company {cik: $cik})-[:HAS_OBSERVATION]->"
                         "(o:Observation {concept_id: $concept_id}) "
                         "WHERE ($ws = '' OR o.workspace_id = $ws) "
                         "RETURN collect(DISTINCT o.period_key) AS periods")
                params = {"cik": slots.entity_cik, "concept_id": slots.concept_id,
                          "ws": workspace_id}
            else:
                query, params = compile_domain_observation(
                    slots, workspace_id=workspace_id, ontology_id=ontology_id, probe=True,
                )
            scope = ({} if ontology_id == "finance" else
                     {"workspace_id": workspace_id, "enforce_workspace_filter": True})
            rows = graph_store.query(query, params=params, database=database, **scope)
        except Exception:
            return GraphProbe(entity_has_concept=False)
        keys = rows[0].get("periods") if rows else None
        periods = tuple(p for p in (keys or ()) if isinstance(p, str) and p.strip())
        return GraphProbe(entity_has_concept=bool(periods), available_periods=periods)

    return probe


def arbitrate(
    slots: ObservationSlots,
    *,
    probe_fn: Optional[Callable[[ObservationSlots], GraphProbe]] = None,
    ontology_id: str = "",
) -> ArbiterHint:
    """Measure slot-resolvability + graph contents → a routing hint (no decision).

    Deterministic decision table (auditable, hot-path-cheap):
      - decomposition failed                       → FAIL
      - concept/entity unresolved (OOV)            → NARRATIVE (chunk/narrative may hold it)
      - period unresolved                          → CLARIFY (ask for the period)
      - all resolved, graph lacks (cik,concept)    → NARRATIVE (qualitative attempt)
      - all resolved, requested period absent      → CLARIFY (offer available periods)
      - all resolved, period present in graph      → STRUCTURED (exact-key compile will hit)
    """
    unresolved = set(slots.unresolved)

    if "decompose_failed" in unresolved:
        return ArbiterHint(route=FAIL, ontology_id=ontology_id,
                           missing_slots=tuple(slots.unresolved),
                           rationale="decomposition failed")

    base = dict(ontology_id=ontology_id, concept_id=slots.concept_id,
                entity_key=slots.entity_cik, period_keys=slots.period_keys,
                missing_slots=tuple(slots.unresolved))

    if "concept" in unresolved or "entity" in unresolved:
        return ArbiterHint(route=NARRATIVE, **base,
                           confidence={"slots_resolved": False},
                           rationale="metric/entity out of closed vocabulary; "
                                     "try narrative/chunk path")
    if "period" in unresolved:
        return ArbiterHint(route=CLARIFY, **base,
                           confidence={"slots_resolved": False},
                           rationale="period not specified; ask the user")

    # all slots resolved — measure the graph
    probe = probe_fn(slots) if probe_fn else GraphProbe(entity_has_concept=False)
    if not probe.entity_has_concept:
        return ArbiterHint(route=NARRATIVE, graph_has_data=False, **base,
                           confidence={"slots_resolved": True, "graph_has_data": False},
                           rationale="graph holds no observation for this "
                                     "(entity, concept); try narrative/chunk path")

    requested = set(slots.period_keys)
    present = requested & set(probe.available_periods)
    if not present:
        return ArbiterHint(route=CLARIFY, graph_has_data=True,
                           available_periods=probe.available_periods, **base,
                           confidence={"slots_resolved": True, "graph_has_data": True},
                           rationale="requested period not in graph; offer available periods")

    return ArbiterHint(route=STRUCTURED, graph_has_data=True,
                       available_periods=probe.available_periods, **base,
                       confidence={"slots_resolved": True, "graph_has_data": True},
                       rationale="slots resolved and observation present; exact-key compile")


# ---------------------------------------------------------------------------
# v2: multi-ontology manifest selection (measure → WHICH ontology)
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class OntologyManifest:
    """A registered ontology's closed vocabulary + entity resolver."""
    ontology_id: str
    registry: ConceptRegistry
    resolver: EntityResolver | ExactEntityResolver


@dataclass(frozen=True, slots=True)
class ManifestMatch:
    ontology_id: Optional[str]
    manifest: Optional[OntologyManifest]
    score: float
    scores: Dict[str, float] = field(default_factory=dict)


def select_ontology(
    metric_surface: str,
    manifests: Sequence[OntologyManifest],
    *,
    scorer: Any = None,
    threshold: float = 0.4,
) -> ManifestMatch:
    """Pick the manifest whose concept vocabulary best matches the metric surface.

    Same measure→hint shape as the arbiter, scaled to N registries: exact
    closed-vocab membership scores 1.0, otherwise the best grounding score
    (bge/lexical) against that manifest's candidate surfaces. Returns the
    top manifest above ``threshold``, else a null match (route to FAIL /
    narrative). v1 (single manifest) is the degenerate case.
    """
    best: Optional[OntologyManifest] = None
    best_score = 0.0
    scores: Dict[str, float] = {}
    for m in manifests:
        if not m.ontology_id.strip() or m.ontology_id in scores:
            return ManifestMatch(None, None, 0.0, scores)
        if m.registry.resolve(metric_surface):
            score = 1.0
        else:
            ranked = ground(metric_surface, list(m.registry.candidate_surfaces),
                            top_k=1, threshold=0.0, scorer=scorer)
            score = ranked[0][1] if ranked else 0.0
        scores[m.ontology_id] = round(score, 3)
        if score > best_score:
            best_score, best = score, m
        elif score == best_score:
            best = None
    if best is None or best_score < threshold:
        return ManifestMatch(None, None, round(best_score, 3), scores)
    return ManifestMatch(best.ontology_id, best, round(best_score, 3), scores)
