# ADR-0244 — Compile role paths for a grouped integer sum

Status — Proposed

## Context

Joining two versions of a customer twice can pair a segment from one
version with a region from another. Removing duplicate amounts can also
collapse two different orders.

## Decision

Offer an explicit SQLite compiler in seocho.semantic_layer.role_sql and a
MetricPlugin adapter for one approved route. Assign a single SQL alias per
ordered edge prefix. Apply equality before reducing to one row per primary
key and group. Two different explicit roles can reach the same table.
Reject invalid chains and unbound fields. Use parameter binding for values.

## Consequences

The host owns the immutable catalog, approved vocabulary pin and read
snapshot. Its revision must change whenever the catalog, approved route or
data changes. Authorization is still enforced by OntologyAgent. The snapshot
callback must honor the full request scope and supply a stable transaction
or immutable database with query_only enabled. Never expose an arbitrary
file path, catalog or extension to an untrusted caller.

The checks scan the fact table and DISTINCT may use temporary storage.
There is no automatic path discovery, time travel, or other SQL dialect.
Remove the adapter to disable the feature. See the
[execution plan](../execplans/semantic-compilation.md).
