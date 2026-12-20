# ADR-0247 — Route an approved aggregate across disjoint partitions

Status — Proposed

## Context

Two agents may connect to servers that both call their database `neo4j`.
The name alone cannot identify which facts to read. Adding two copies of
the same partition would double its contribution. Missing one can leave a
plausible total. The host knows which datasets are disjoint and which
targets are replicas.

## Decision

Keep single-target reads as the default. Offer a Rust library for one
reviewed metric, entity and immutable snapshot across known partitions.
The host supplies the required partition IDs independently of the
routing manifest. Select exactly one approved replica per partition.
A missing placement, failed coverage check, stale grant or invalid
integer sum withholds the entire answer.

Keep the operation in a Tokio process. Share a caller limit across its
routers and a statement limit across users of a physical database pool.
Allow the operator to enable bounded concurrency and workspace batching.
DozerDB handles traversal and aggregation. Only coverage and integer
observations cross the driver boundary. A remote deployment or dedicated
worker remains an operational choice when isolation demands it.

## Consequences

The host must prove the partition, entity, revision, unit and access
contracts. Multiple databases cannot provide a shared snapshot through
this API. Each accepted query incurs validation and additional calls
for distinct pools. Timing and coverage belong to the report.
Use [the routing guide](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#scoped-aggregate-routing)
to reproduce the fixture and review limitations. Existing Python traffic
and the standalone reader keep their current paths.
