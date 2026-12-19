# Check the meaning of imported report columns

This plan follows `docs/maintainers/EXECPLAN_SPEC.md`.

## Purpose / Big Picture

An analyst grouping orders by customer region should see both billing
and buyer roles. A tenant and customer ID together identify a customer.
Omitting either can duplicate revenue.

## Progress

- [x] Compare the source, conversion and export by physical table and key.
- [x] Route approved columns into the report compiler.
- [x] Test incomplete keys, distinct roles and changes to a saved binding.

## Surprises & Discoveries

A grouped join can be absent while both individual foreign key (FK)
pairs remain. The parallel-role test in `tests/seocho/test_ossie_import.py`
models this case.

## Decision Log

Keep converter and Auto Ontology (AO) dependencies in the example.
Call the SDK with validated documents. A role is one named relationship
with all its column pairs. Preserve its identity through compilation.

## Outcomes & Retrospective

The adapter can refuse a questionable lookup before SQL runs. It requires
the original model and cannot recover intent from an exported hint alone.

## Context and Orientation

Ossie declares relationships. AO represents a business concept with a
Term whose attributes refer to physical columns. In
`src/seocho/semantic_layer/`, `_ossie_projection.py` resolves both formats,
`ossie_import.py` checks their agreement, and `report_paths.py` maps a
physical column with a path to one host-approved report field.

## SEOCHO Evidence Contract

Keep the workspace, dataset, version, reference occurrence, entity,
destination attribute and full FK pairs. Report ambiguity, insufficient
evidence and stale approval separately. The host controls the snapshot.

## SEOCHO Review Panel

The professor_agent lens checks that two roles can produce equal totals
but different groups. The software_engineer_agent lens requires an
independent binding per occurrence. The computer_systems_agent lens
rejects partial searches and invalid constraints. A wrong region or
a selectable incomplete key would invalidate the approach.

## Cost, Latency, and Provider Policy

Use metadata queries only for the audit. No model or graph service is
needed. There is no latency or benchmark accuracy claim.

## Plan of Work

Index qualified identities, enumerate directed paths and validate selected
hops. Compile all PostgreSQL role pairs in `role_sql.py` and verify target
primary keys in `verified_sql.py`.

## Concrete Steps

Run from the repository root.

    uv sync --locked --extra ci
    uv run pytest -q tests/seocho/test_ossie_import.py
    bash scripts/ci/run_basic_ci.sh

## Validation and Acceptance

Tests should pass, including a single join with two equalities and a
rejected filter using a grouping approval. Follow the handoff contract
for the optional AO example.

## Idempotence and Recovery

Rebuild on a fresh snapshot and review a new pin after a change. Stop
requests using the adapter to roll it back. No database migration.

## Artifacts and Notes

The tests contain synthetic documents and a simulated database cursor.
Keep actual exports private.

## Interfaces and Dependencies

`ImportAudit.inspect` takes a `Reference` and an optional `Binding`.
`report_column` adds an approved dataset and returns a `Column`.
The verified reporting path uses an existing PostgreSQL connection.
