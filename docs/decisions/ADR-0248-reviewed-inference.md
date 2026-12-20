# ADR-0248 — Execute a reviewed relationship chain and audit its alternatives

Status — Proposed

## Context

A requester's home office may often handle their tickets. One ticket
assigned to another office disproves the rule that those roles always
agree. A correct final region can conceal a wrong office.

## Decision

Give an application two independent entry points. An opt-in agent metric
expands an explicitly reviewed chain into a verified, parameterized SQL
lookup. Check the identity of each intermediate row. Use the existing
ontology journal for approval and receipt checks.

Offline, search a bounded graph of authorized assertions for alternate
paths to the same endpoint table. Check a proposed equivalence on concrete
entities and return the supporting edges. Require separate human review
before creating a binding. No rule discovery or graph fallback runs in
the metric.

## Consequences

The agent's freshness check repeats the read. Physical and semantic
validation add work. Exposing intermediate IDs requires permission for
the full path. The host owns graph slice completeness, source isolation,
current model checks and consistency across systems. The first version
supports only directed, single-key, functional paths.

See the [handoff contract](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#infer-a-relationship-and-check-alternatives)
and the [worked example](../../examples/reviewed_inference.py).
