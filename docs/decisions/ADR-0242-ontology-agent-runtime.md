# ADR-0242 · Opt-in ontology memory agent

- Date: 2026-12-18
- Status: Proposed, with an opt-in implementation
- Extends [ADR-0241](ADR-0241-agent-memory-evidence.md)

## Decision

An explicit agent object and an optional runtime router own the new read and
write contracts. Keep existing clients, public memory routes, transaction
projectors and graph chat behavior stable. Each agent deployment owns a
dedicated PostgreSQL schema and one dedicated graph database. A second graph
target requires its own journal. The v1 outbox cannot acknowledge two targets
independently.

Use the ordered revision log for the knowledge cutoff. Store effective intervals
and explicit corrections in a versioned payload. A later assertion does not
implicitly resolve a dispute. Treat archive as a barrier even for historical
reads. Separate private working context from shared history. Derive permissions
from the authenticated subject and workspace. Recheck before disclosure.
Keep references in receipts separate from text. Never use shared client state.

Compile a question against a finite set of directed relations or approved
metrics. Parameterize values and refuse unrecognized or ambiguous requests.
A separate plugin owns metric certification and SQL execution. Unknown
credentials or missing source grants confer no access.

## Consequences

Each graph answer requires a journal check and an exact projection match.
Outages can reduce availability. A straggling projection cannot endorse an
old answer. The system cannot retract answers already released. A graph
archive removes the derived paths, while authoritative history remains
subject to operator retention. Unmounting the new router restores the
previous HTTP surface without deleting history.

## Ontology as memory

A workspace has a journal of proposed definitions and a separate stream of
reviewed vocabularies. An agent can recall a term by alias, inspect its source,
propose changes and replay earlier definitions. An authorized reviewer promotes
an immutable candidate against a specific prior vocabulary revision. This
applies only to the new memory namespace. It does not publish to the SDK's
independent offline ontology lifecycle.

Pin routing rules, directed roles, endpoint concepts and property constraints.
A changed definition requires explicit fact revalidation. Display synonyms
may evolve without forcing a graph rewrite. Keep pending proposals out of
retrieval. Never import arbitrary generated code as a rule.

## Hosting and transfer

Opt in through the synchronous facade with explicit fact and evidence
arguments. The separate service host authenticates signed workspace,
subject, agent and session claims against an operator grant list.
Recheck shareable receipts against the recipient's present permissions.
Private work has a separate grant and expiring store. A session transfer
moves an unexpired note between equally scoped sessions by explicit grant.
It leaves the shared journal and outbox untouched. The isolated test
and configuration are in [Agent memory](../AGENT_MEMORY.md#isolated-service).
