# Offer approved aggregates without exposing physical schema

## Purpose / Big Picture

Allow a delivery agent to request a reviewed regional count while the
host controls the relationship, filters, PostgreSQL transaction and output.

## Progress

- [x] Check the existing catalog, import auditor and memory handoff.
- [x] Validate complete typed keys and named roles against one snapshot.
- [x] Test withdrawal, wrong roles, provider guesses and fresh execution.

## Surprises & Discoveries

Two legal roles can produce the same overall count. A syntactically valid
model choice can answer the wrong question.

## Decision Log

See [ADR-0252](../decisions/ADR-0252-semantic-reports.md). Preserve explicit
bindings even when a ranked suggestion looks better.

## Outcomes & Retrospective

The fixture exercises physical and business roles together. A missing
role now needs host confirmation even if a model fills every argument.
Live retrieval accuracy across other schemas remains open.

## Context and Orientation

Use the optional Auto Ontology metadata connector, existing report path
resolver, SQL handoff and SQL router. A role is a name for one directed
group of column pairs.

## SEOCHO Evidence Contract

Bind the workspace, dataset, export digest, key types, role sources,
reviewed filters and output. Publish only approved aggregate values.

## SEOCHO Review Panel

Check for tenant crossover, stale receipts, semantic vetoes, fallback
after a role change and disclosure through errors.

## Cost, Latency, and Provider Policy

No required model. Use only synthetic prompts for provider tests.
Track input and completion tokens separately from database work.

## Plan of Work

Build the registry on each read, route an independently chosen report
through the existing receipt checks, then filter output values.

## Concrete Steps

Run the [delivery fixture](../../examples/auto_ontology/README.md#offer-a-semantic-report).
Run `bash scripts/ci/run_basic_ci.sh` separately without a database.

## Validation and Acceptance

The June East count changes from four pickups to one destination.
Reject a partial tenant key. Withhold results after withdrawal.

## Idempotence and Recovery

Use a fresh disposable service for the fixture. Remove the tool to roll
back. A new meaning requires fresh approval.

## Artifacts and Notes

Track the synthetic fixture and tests. Keep live provider traces private.

## Interfaces and Dependencies

The SDK accepts a host snapshot factory. PostgreSQL integration uses
the existing optional postgres extra.
