# ADR-0245 — Reuse a reviewed report definition across agents

Status — Proposed

## Context

A follow-up can accidentally change buyer region to seller region, lose a
filter or replay an old total. Sending the conversation to a model on
every turn also makes each report depend on another interpretation.

## Decision

Use an opt-in host API with four mutually exclusive inputs. An explicit
plan goes straight to SQL. Column lookup requires a unique path for
each unbound occurrence. Never select the shortest path on a tie or
let a dimension implicitly bind a filter. A saved reference goes through a current
ontology receipt and compiles again. A bounded menu may use one model
choice, either as text or as a named function with a validated index.
The host supplies required filters and an independent output contract
on every path.

Keep typed filters in the host's private store and the plan digest in
the existing memory journal and graph projection. A separate reviewer
must confirm the original definition before publication. Require both
a new subject and a new agent identity. An explicit change compares the
previous value before replacing or removing a filter. The author and reviewer must agree on
the complete set of permissible edit groups. The host rechecks access and
the current binding. A new definition requires its own publication.

Reuse the alias rules from [ADR-0244](ADR-0244-role-sql.md). Require
unique target keys in this stricter path. Preserve the existing SQLite
adapter for historical data with duplicate versions.

## Consequences

This avoids model calls on structured requests. A saved reference adds
two logical receipt checks and can fail while the projection catches up.
A private copy alone cannot convey a withdrawal. A host with its own
current, authorized registry could implement equivalent checks.

The host controls the data snapshot, stable dataset identity, access,
private storage and provider. Journal and host writes are separate.
Missing payloads stop the read. Publish a fresh reference after a failed
write and retire old payloads under the host retention policy. Removing
the router disables the feature without a migration or runtime change.

See the [contract](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reuse-a-reviewed-sql-report)
and [execution plan](../execplans/verified-sql.md).
