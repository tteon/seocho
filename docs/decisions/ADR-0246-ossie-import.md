# ADR-0246 — Check imported relationship roles before SQL lookup

Status — Proposed

## Context

Two business roles can collapse into one grouped join during model
conversion. A single column hint can also omit a tenant key. A correct
grand total does not verify how sales were attributed to each region.

## Decision

Offer a read-only adapter to [reviewed SQL reports](ADR-0245-verified-sql.md).
Use the original named relationships for discovery. Require complete,
independent database evidence and the host catalog for a report column.
Keep composite keys together through PostgreSQL compilation. Stop on
incomplete evidence. An automatically chosen shortest path could answer
a different question. Inferring a composite key from unrelated column
pairs could multiply facts.

## Consequences

Hosts must retain the original model and current native snapshots, supply
a new revision for relevant changes, and authorize each use. Rebuilding
the audit reads PostgreSQL metadata. Conservative drift checks can stop
unrelated fields. Without the adapter all existing routes remain available.
No upstream service, model schema, runtime policy or stored receipt changes.

See the [contract](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#check-imported-ossie-roles-before-report-lookup)
and [execution plan](../execplans/ossie-import.md).
