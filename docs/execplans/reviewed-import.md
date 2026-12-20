# Recheck both roles before another agent runs an imported report

## Purpose / Big Picture

Preserve the business meaning of a reviewed aggregate across imports.
A shipment to Canada can belong to a buyer in the United States.

## Progress

- [x] 2026-12-20. Reproduced the roles with synthetic orders.
- [x] Added per-reference resolution and a read-only tool example.
- [x] Checked local import, confirmation, transport and refusal cases.

## Surprises & Discoveries

A list of complete candidate paths can omit a valid prefix. Walk the
original selection to identify the first broken edge.

## Decision Log

[ADR-0249](../decisions/ADR-0249-reviewed-import.md) separates name
resolution, physical evidence and reviewed execution.

## Outcomes & Retrospective

The reader can get fresh totals while keeping the two role choices.
A real deployment must supply caller access and a consistent model view.

## Context and Orientation

The host owns the registry and approved catalog. The optional MCP tool
calls the same report code as a Python consumer.

## SEOCHO Evidence Contract

Keep the order and roles fixed. Change a description, remove or rename
a relationship, or change its key. Compare exact grouped rows and the
first rejected step. Use synthetic inputs only.

## SEOCHO Review Panel

Check semantic identity, read-only transactions, subject isolation,
approval freshness and errors visible to the caller. A successful catalog
lookup alone provides insufficient evidence to execute a report.

## Cost, Latency, and Provider Policy

The report path invokes no provider. Four journal checks and repeated
compilation trade extra work for a current approval. No latency claim.

## Plan of Work

Resolve every reference, validate an independent approval and run the
existing SQL compiler. Register the tool only on an authenticated host.

## Concrete Steps

Run from the checkout root.

```sh
uv run --locked --extra dev pytest -q tests/seocho/test_ossie_import.py tests/seocho/test_ao_reports.py tests/seocho/test_verified_sql.py
bash scripts/ci/run_basic_ci.sh
```

## Validation and Acceptance

Unreachable references win over invalid bindings. A surviving route
cannot replace the chosen one. Reject withdrawn receipts and mismatched
callers. Live smoke used a disposable database and synthetic UserInfo.
Production SSO, remote export consistency and performance remain untested.

## Idempotence and Recovery

Disable the registration for rollback. For changed execution dependencies,
review a new plan before replacing the registry entry.

## Artifacts and Notes

See the [host guide](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reuse-an-approved-report-after-import)
and the optional Auto Ontology example.

## Interfaces and Dependencies

Existing APIs retain their strict pins. The optional HTTP tool depends
on the host's Auto Ontology MCP distribution. The core adds no dependency.
