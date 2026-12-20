# Verify a derived answer and expose counterexamples

## Purpose / Big Picture

An agent answering a question about a ticket's requester needs a specific
relationship. A reviewer needs to see where using the assignment instead
would change that answer. Support both tasks without requiring a second
database for each question.

## Progress

- [x] 2026-12-20. Inspected the existing journal, metric and verified report interfaces.
- [x] Added explicit composition, SQL projection and bounded offline audits.
- [x] Exercised the helpdesk example and independent PostgreSQL and graph checks.

## Surprises & Discoveries

Two countries can map to the same zone. Comparing only the final answer
misses a changed path. Include every intermediate key in the revision.

## Decision Log

Use the approved route for a fresh query. Keep alternative path enumeration
out of the request path. [ADR-0248](../decisions/ADR-0248-reviewed-inference.md)
records the reasons and limits.

## Outcomes & Retrospective

The fixture yields a concrete disagreement between a person's home office
and an assigned office. More complex policies need their own evidence
and review. The local tracker was unavailable in this checkout.

## Context and Orientation

The host supplies a current program of directed relationships and a scoped
transaction. The ontology journal records an approved question and metric
ID. The metric returns a target and an ordered proof. Graph inspection
uses a separate, authorized list of role-labelled records.

## SEOCHO Evidence Contract

Hold the subject, table identities and source data fixed. Compare primary
keys and proof paths, including missing rows. Test key edits separately
from renames and order changes. Omit private records from shared reports.

## SEOCHO Review Panel

Semantic review requires a counterexample before treating similar paths
as different on the fixture. Engineering review requires stale proof and
authorization tests. Systems review accepts repeated reads for freshness.
Revisit that cost after measuring a production-like workload.

## Cost, Latency, and Provider Policy

No provider calls. Freshness repeats the SQL lookup and schema checks.
Graph work has explicit size and depth limits. No latency claim.

## Plan of Work

Expand named rules to ordered steps. Compile those steps through the
existing verified report code. Search for alternate paths separately.
Exercise both with a self-contained example and a unit suite.

## Concrete Steps

From the repository root, run the following commands.

    uv run --locked python examples/reviewed_inference.py
    uv run --locked --extra dev pytest -q tests/seocho/test_inference.py
    bash scripts/ci/run_basic_ci.sh

## Validation and Acceptance

Expect Office/East for the requester and a counterexample involving West.
A missing role cannot select a surviving alias. Changing an intermediate
ID invalidates the receipt even when the target stays the same.

## Idempotence and Recovery

Rerun against fresh in-memory fixtures. To disable the feature, remove
the metric adapter and stop registering its question bindings. No schema
migration or graph cleanup is needed.

## Artifacts and Notes

The repository carries the demo and deterministic tests. Database experiments
remain separate from the CI fixtures.

## Interfaces and Dependencies

Use the [handoff contract](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#infer-a-relationship-and-check-alternatives).
The new modules reuse the existing compiler and agent metric protocol.
