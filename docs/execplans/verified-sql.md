# Share a reviewed analytical plan across agents

## Purpose / Big Picture

A sales agent can hand a reviewer a buyer-region report. A second analyst
can change the reporting year without losing the segment or paying a model
to reconstruct the first query.

## Progress

- [x] Inspect the current SDK, role compiler and memory receipts.
- [x] Exercise scoped approvals, explicit edits and bounded execution.
- [x] Test the provider boundary and record limits.
- [x] Bind dimensions and filters independently with bounded discovery.
- [x] Enforce required filters and validate named function choices.

- [x] Require reviewed edit groups and bind a replacement on one snapshot.

## Surprises & Discoveries

The existing compiler allows historical versions under one customer key.
The strict path needs a separate cardinality contract.

## Decision Log

Keep the old adapter unchanged. Use an explicit host request and allow one
bounded model choice only when the host supplies a finite menu.

## Outcomes & Retrospective

Validated direct SQL, reviewed follow-ups, review withdrawal and bounded
menu selection. Separate prior context from the current instruction.
A host can also avoid calls with a structured plan alone. The added value
of a receipt is checking the current approval before releasing results.

## Context and Orientation

See ADR-0244 and seocho.memory.agent. Working notes do not grant access.

## Plan of Work

Verify the role bindings, pin the output and filters, then consult a live
receipt only when a user requests a saved meaning. Execute fresh SQL.

## Concrete Steps

Run uv run python -m pytest -q tests/seocho/test_verified_sql.py and the existing
tests/seocho/test_semantic_role_sql.py, then bash scripts/ci/run_basic_ci.sh.

## Validation and Acceptance

Keep distinct role paths and equal amounts. Reject extra columns, stale
edges, unapproved revisions, conflicting edits and excess model calls.

## Idempotence and Recovery

Use a new reference for a changed meaning. Archive the old graph fact
to withdraw access. Hosts own the private payload store and retention.

## Artifacts and Notes

Track the example and tests. Keep provider outputs outside Git.

## Interfaces and Dependencies

Use the existing OntologyAgent, DB-API read snapshots and a host callback.

## SEOCHO Evidence Contract

Bind the approved catalog, dataset, policy, workspace and evidence sources.
Recheck read access for each consumer.

## SEOCHO Review Panel

Review wrong-role joins, output width and memory bypass independently.

## Cost, Latency, and Provider Policy

Count both input and output. Direct requests have no provider dependency.
Do not infer live latency or benchmark gains from fixtures.
