# Keep customer roles consistent in grouped sums

## Purpose / Big Picture

An order must count once per region that satisfies its segment filter.
The role path is an ordered list of relationship names from that order.
The same customer step must bind the same customer row in both roles.

## Progress

- [x] (2026-12-19) Reproduce mixed versions and equal amounts.
- [x] (2026-12-19) Compile the reviewed paths and exercise the agent grant check.

## Surprises & Discoveries

Two different orders with the same amount expose a second failure in a
seemingly reasonable repair using DISTINCT inside SUM.

## Decision Log

[ADR-0244](../decisions/ADR-0244-role-sql.md) limits the operation to one
equality, a dimension and an integer sum. A repeated dataset, path longer
than eight edges or absent binding requires clarification.

## Outcomes & Retrospective

The synthetic regression yields EAST 250. Changing the second buyer role
adds WEST 50. Dropping fact identity yields 450 or 150.

## Context and Orientation

See src/seocho/semantic_layer/role_sql.py and the existing
src/seocho/memory/agent/service.py grant and receipt checks.
Use [the graph handoff](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md) for wider evaluation.

## SEOCHO Evidence Contract

Keep the source grant, vocabulary pin, revision and catalog evidence together.
An empty or oversized result is unsupported. This example measures correctness
on synthetic data only.

## SEOCHO Review Panel

Check the join aliases, parameter binding, grant revocation, data revision
and the two repeated amounts in the test. Live evaluation remains open.

## Cost, Latency, and Provider Policy

No provider is needed. Planning checks scan the source and grouping can
require temporary storage. No latency claim is made.

## Plan of Work

Declare the approved edges, fields and measure. Pass the role names and
predicate value to compile_sum. Inspect the returned paths and execute the
SQL with its arguments on the same snapshot.

## Concrete Steps

From the repository root run
    uv run pytest -q tests/seocho/test_semantic_role_sql.py

## Validation and Acceptance

The regression must pass and a reader losing access to orders must receive
unsupported on the next call.

## Idempotence and Recovery

The test rebuilds a disposable in-memory database. Omit the metrics argument
to restore the default agent.

## Artifacts and Notes

The test includes a complete local catalog and both negative controls.

## Interfaces and Dependencies

Use GroupSum.from_mapping for untrusted structured input. RoleMetric binds
the request entity to a text filter and accepts at most 16 groups within
the existing 256-character response limit. The standard library provides SQLite.
