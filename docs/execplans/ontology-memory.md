# Revalidate shared facts when a second agent asks


This plan follows [EXECPLAN_SPEC.md](../maintainers/EXECPLAN_SPEC.md).
Update the progress, discoveries, decisions and outcomes as the work changes.

## Purpose / Big Picture


A second agent may repeat a stale number after a correction or a revoked
grant. A caller can now pin a question to its source revision and check the
receipt under the reader's own access policy. The example shows when the
reader must withhold the answer.

## Progress


- [x] (2026-12-18) Defined the directed relationship and correction examples.
- [x] (2026-12-19) Added the opt-in client, signed service scopes and note transfer.
- [x] (2026-12-19) Ran the example against disposable PostgreSQL and DozerDB services.

## Surprises & Discoveries


Reissuing a document can leave its value unchanged. Comparing answer text
misses that change. Also, a reused policy version can hide a source change,
so a private note must be partitioned by both version and sources.

## Decision Log


Follow [ADR-0242](../decisions/ADR-0242-ontology-agent-runtime.md). The journal
owns revisions. The graph must confirm the selected revision. Only the
dedicated host starts a projector. The default SDK path stays opt-in for
evidence and existing clients can continue indexing text.

## Outcomes & Retrospective


The local host can recover a committed correction after restart. An old
receipt becomes unusable for the latest answer. Historical lookup still
requires current access. Operator grants and schema review remain manual.

## Context and Orientation


See [issue 801](https://github.com/tteon/seocho/issues/801) and
[agent memory](../AGENT_MEMORY.md). The ledger, graph adapters and
vocabulary live in src/seocho/memory/agent. The runtime binds authenticated
subjects to workspaces, agents and sessions. Private notes have a separate
lifetime and never enter the shared evidence journal.

## SEOCHO Evidence Contract


The question binds an entity and direction to an approved relationship.
The CEO example requires a Person connected to a Company by CEO_OF.
The receipt identifies the ontology, memory revision and source span.
Missing evidence, conflicts and a lagging projection yield no answer text.
The host accepts neither a guessed replacement nor a reviewer identity
supplied in the request body.

## SEOCHO Review Panel


The professor_agent lens asks if a corrected source can be distinguished
from equal text. The software_engineer_agent lens requires retry safety,
typed inputs and tests of forbidden access. The computer_systems_agent
lens requires bounded scratch storage and replay after projection failure.
These checks favor explicit revisions and a durable outbox.

## Cost, Latency, and Provider Policy


A lookup reads the journal and projection. The worker polls between passes.
No model, embedding call or offline reasoner is required for this path.
Single-host tests establish behavior only. Production throughput is unknown.

## Plan of Work


Approve a vocabulary using a distinct reviewer. Submit one fact through
the SDK and project it. Reissue and correct it. Check the old receipt in
a later session before and after a grant change.

## Concrete Steps


Run from a source checkout with the dependencies listed in the agent guide.

    python -m examples.agent_memory.ontology_demo
    python -m pytest -q tests/seocho/test_ontology*.py
    python -m examples.agent_memory.live
    bash scripts/ci/run_basic_ci.sh

## Validation and Acceptance


Require the current value after sync, no current answer on an obsolete
reference and no restricted historical answer. Verify denied workspace
overrides, expiration, restart and a single successful note move.

## Idempotence and Recovery


Reuse a request ID only for identical input in the same scope. Restart the
dedicated worker to retry pending events. Stop this host and omit the
optional client arguments to roll back. Keep the journal for recovery.
The live check removes only its own disposable containers.

## Artifacts and Notes


Use examples/agent_memory/live.py for the isolated check and
tests/seocho/test_ontology_service.py for fixture regressions. Keep tokens,
operator policy files and content-bearing logs outside source control.

## Interfaces and Dependencies


Seocho.add accepts FactInput and Seocho.ask_response accepts EvidenceQuery.
runtime/ontology_agent_server.py exposes the FastAPI factory. PostgreSQL
stores revisions and DozerDB serves the projection. Orchestration, tracing
and the single-tenant deployment baseline are unchanged.

Revision note (2026-12-19). Recorded the working host and the source grant
partition after testing correction and revocation across sessions.
