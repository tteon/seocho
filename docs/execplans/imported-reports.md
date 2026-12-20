# Compile an imported report and diagnose its JOIN hints


## Purpose / Big Picture


A buyer and a payer can have different cities. A host can request the buyer's
city through an approved relationship and find out whether an imported hint
suggested billing. The database evaluates the approved plan.


## Progress


- [x] Inspected the existing importer, router and compiler.
- [x] Test and connect role checking to the executable report.


## Surprises & Discoveries


A single column hint cannot encode a multi-column key. A role can also
require more hops than the shortest path.


## Decision Log


Extend ADR-0246 on top of ADR-0245. The importer already reconciles the
three documents. Bind each occurrence before invoking existing SQL checks.
A wrong hint is a diagnostic only. An unresolved path stops execution.


## Context and Orientation


A reference is one use of a field for grouping or filtering. A binding
pins its ordered relationship names and the fingerprint of that occurrence.
In `src/seocho/semantic_layer`, `ossie_import.py` validates the mapping,
`report_paths.py` selects named fields, and `sql_router.py` authorizes
execution through `verified_sql.py`.


## Plan of Work


Test two roles and an incomplete key first. Add a typed host request for the
existing router. Do not change a provider or grader default.


## Concrete Steps


    uv sync --locked --extra dev
    uv run pytest -q tests/seocho/test_ossie_import.py
    bash scripts/ci/run_basic_ci.sh


## Validation and Acceptance


Inspect the bound query and its parameters. Unapproved roles, stale pins,
missing filters or denied sources must prevent a report.


## Idempotence and Recovery


All new behavior is opt-in. Repeat tests in a fresh transaction. To revert to
existing routes omit the new request.


## Artifacts and Notes


Keep production catalogs, traces, live data and credentials outside Git.
The examples and tests use synthetic names.


## Interfaces and Dependencies


Use host-owned typed objects and a PostgreSQL read-only snapshot. Preserve
workspace policy, DozerDB, the OpenAI Agents SDK, provider-neutral tracing
and offline-only ontology reasoning. No additional runtime package is needed.


## SEOCHO Evidence Contract


A path is a sequence of relationships. Each report retains source and key
binding evidence. A per-reference status shows an incomplete key or conflicting
hint. Missing approval or a missing field raises `Clarify`. A suggestion
cannot prove a role.


## SEOCHO Review Panel


Semantic review favors separate role bindings because totals may hide a swap.
Software review favors one route so an import cannot skip required filters.
Systems review accepts fresh metadata reads to catch changed keys. Revisit
this cost only with measured query counts and equivalent invalidation.


## Cost, Latency, and Provider Policy


The imported route performs catalog reads and invokes no model or memory
service. Provider experiments are separate and bounded. Test fixtures cannot
establish production performance.


## Outcomes & Retrospective


In a disposable PostgreSQL 17 fixture, six reviewed roles across six data
states and five independent imports agreed with the direct compiler on all
180 results and their contributing rows. Checking the three documents and
live keys added three reader statements per report. All 30 revocations
denied access. In a separate synthetic prompt check, both model interfaces
chose a role on all six deliberately ambiguous questions in both snapshots.
Require a host decision when a role is ambiguous.
