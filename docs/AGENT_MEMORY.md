# Agent memory and evidence

When a board note corrects a directory, an agent needs to know **which
relationship changed, which revision it read and whether it may cite the
source**. An embedding can find both notes. A similarity score cannot settle
the dispute.

## Run the correction example

From a source checkout, run the [offline example](../examples/agent_memory/receipt.py).

```bash
uv run --locked --python 3.12 python examples/agent_memory/receipt.py
```

The application receives two authorized revisions of the same claim. In this
example the second source explicitly corrects the first. The graph watermark
is the most recent sequence the graph has applied. The demo supplies that
number to show both sides of the update.

| Required revision | Graph watermark | Decision | Evidence used |
|---|---:|---|---|
| 1 | 1 | Alex Kim | Directory, revision 1 |
| 2 | 1 | Withhold the name | None. The graph is behind. |
| 2 | 2 | Jane Park | Board note, revision 2 |

The demo uses real SEOCHO contracts and fixed data. It has no model,
database, background worker or automatic conflict resolution. Its
application code chooses to withhold stale answers. Remove the relationship
or reverse its endpoints and the answer becomes unsupported.

## What exists today

| Responsibility | Existing surface | Boundary |
|---|---|---|
| Check graph shape | `Ontology.validate_extraction(..., closed=True)` | Checks declared labels, relationship endpoints and their types. A valid edge can still describe an incorrect fact. |
| Identify a change | `MemoryRevision` | Carries the workspace, memory ID, revision, sequence, source reference, event time and ingestion time. Supersession is explicit. |
| Check visibility of a committed revision | `CausalToken` and `ContextEnvelope.stale_targets` | Compares supplied projection watermarks with the required sequence. A missing watermark counts as stale. |
| Explain what was used | `MemoryUsageReceipt` and `AnswerReceipt` | Carry evidence references, missing slots and versions. The caller supplies the evidence and status. |
| Ask about an indexed graph | `Seocho.local(...).ask_response(...)` | The answer envelope can include selected triples and support. The local structured path has its own query diagnostics. |
| Search or archive a memory | `Seocho.remote(...)` | The HTTP runtime owns access and archive policy. Archiving differs from removing a local graph source. |

The first four interfaces are building blocks. The regular `add` and `ask`
workflow does not automatically create the demo's revision history or
receipts. See [SDK boundaries](SDK_CONTRACT.md), [query routing](QUERY_ARCHITECTURE.md)
and [memory sharing](MEMORY_SHARING.md).

## Design proposal for a memory agent

The milestones below motivated [ADR-0241](decisions/ADR-0241-agent-memory-evidence.md).
For the opt-in implementation and its limits see [Using the client](#using-the-client). Keep the SDK small and put the policy decisions at the boundaries
that already own them.

### 1. Bind answers to evidence before sharing them

For each request, resolve the authenticated workspace and permitted sources
before retrieving candidates. Capture the ontology version, required
relationship, direction and remaining information needed to answer.
The example requires `Person -[:CEO_OF]-> Company`. Reject an edge about
the founder even if its text scores higher.

Carry references to the authorized revision, source span and relationship
through retrieval and synthesis. Create the receipt on the request that used
them. Recheck source access at handoff. The most recent query on a shared
client may belong to someone else. A receipt records what happened and
cannot grant access.

**Acceptance test.** Revoke access between selection and handoff. The
recipient gets no restricted text, graph IDs or cached answer. Replay the
same request in two workspaces with identical entity names and verify that
neither request can supply the other's receipt.

### 2. Give each agent a small working context

[Letta's memory blocks](https://docs.letta.com/v1-sdk/memory/memory-blocks)
offer a useful pattern for bounded, editable or read-only context. Reserve a
small read-only section for current scope and policy. Keep the agent's task
notes private and editable. Bring in shared claims on demand with their
evidence references. A model can propose a correction. Only the authorized
write path can promote it to shared knowledge.

[Mem0's scoped add and search workflow](https://docs.mem0.ai/platform/quickstart)
shows how to keep the caller interface simple. Keep SEOCHO's scope explicit
through the runtime, including the session and agent when applicable. Apply
access checks before ranking and recheck them on cache hits. Include scope,
database, ontology version and revision in the cache key.

**Acceptance test.** Switch sessions, databases and policy versions. A
private note must never become a shared claim or be reused outside its scope.
Enforce the context limit by dropping optional evidence before policy.

### 3. Separate a change in the world from a correction in the record

[Zep's fact timestamps](https://help.getzep.com/facts) distinguish when a
relationship holds from when the system learned or invalidated it. Extend
the existing revision model with explicit validity intervals when the
source supplies them. Preserve unknown dates. Keep the time of ingestion
independent from the time a role changed.

A late notice that Jane took office on Monday should change the answer to
"Who led on Tuesday?" while preserving what the agent knew on Tuesday.
When equally credible records conflict, request clarification or show
the conflict. Avoid treating the newest ingestion as the winner.

**Acceptance test.** Replay late arrivals, retractions, duplicate events
and lagging graph updates. Test both the historical fact and the answer
available at the earlier knowledge cutoff. After an archive, verify the
graph, search index, cached answer and source preview separately.

## Connecting an analytics plugin

An analytics adapter can supply versioned business definitions, permitted
table and column references and the origin of a result. The SQL system
continues to own its query, data permissions and result freshness. The graph
agent needs an explicit mapping from those definitions to ontology concepts.
For example, a customer can pay for someone else's order. Check the payer
role and aggregation grain before treating a payment total as evidence.
Keep SQL validation on the SQL side and Cypher validation in the graph
engine. This proposal does not ship a built-in Auto Ontology connector.

## Evaluation

Use a fixed source history and pair every test with an out-of-scope,
superseded or ambiguous case. Report unsupported answers, stale answers,
incorrect abstentions, cross-scope disclosures and evidence coverage
separately. Track prompt tokens and calls alongside answer correctness.
See the [Graph-RAG handoff](GRAPH_RAG_AGENT_HANDOFF_SPEC.md) and
[experiment guide](EXPERIMENT_PLATFORM.md).

## Remembering the ontology

Run `python examples/agent_memory/ontology_demo.py` with the package installed.
The example asks who leads Acme before and after a reviewer changes the meaning
of CEO_OF. The second lookup returns `needs_revalidation`. An earlier `known_at`
sequence still explains the old answer, subject to current access and archives.

`seocho.memory.agent` is an opt-in SDK. Each workspace has an append-only
journal. Proposals carry their source, span and effective interval. Use
`agent.ontology.teach` for an alias, question or definition and `propose` for a
whole schema. Inspect pending changes separately. A different authorized
reviewer approves against the current head. Use `recall` for an effective
snapshot, `lookup` for terms and `timeline` for history. Changing definitions
can invalidate facts across the whole schema. A wording-only question update
can reuse facts. Retain the source documents with an independent access policy.

A trusted host constructs scopes and resolves current grants on every call.
Use `PostgresJournal` for durable state and `DozerGraph` for a replayable
projection. Schedule `sync(workspace_id)` after writes. The in-memory versions
are for tests. A lagging graph can return `stale`. Hand off the receipt ID for
a fresh check. The default note store is process-local. Archive hides historical
facts from recall, leaving the journal subject to your retention controls.
Mount `runtime.ontology_agent_api.build_ontology_agent_router` only behind
the principal middleware and a server-side scope resolver.

The demo handles registered question templates and binary named entities
with unique string names. Unsupported and conflicting requests abstain.
The metric provider under `examples/auto_ontology` is a separate optional
package for host-approved queries. The host owns database permissions,
identity, workspace isolation and the accuracy of its sources.

### Corrections and retries

Without a supplied `valid_from`, a fact starts at the first accepted write.
Use the same request ID and the same inputs on retries. An identical replay
returns the first revision, including after a vocabulary update. It does not
revive an archived fact. Corrections name the revisions they replace. A
reviewer can revalidate a live, unsuperseded revision under a changed
definition. Revalidation preserves the prior upper bound (exclusive).
A metric with no matching entity returns `unsupported`, including for counts.

Increase the major version when changing the meaning fingerprint. Changes
to aliases or routing alone require at least a minor increase. A cosmetic
change such as reordering aliases permits a patch release. The comparison
uses the numeric core of the version. These checks apply at approval.

### Using the client

From a source checkout, a trusted application can inject a local agent.
Here the host determines the caller and reviewer. Keep the object that
assigns grants out of untrusted code.

```python
from examples.agent_memory.ontology_demo import ADMIN, ALICE, JAN, Q, ROUTES, access, vocabulary
from seocho import Seocho
from seocho.memory.agent import (
    EvidenceQuery, FactInput, InMemoryGraph, InMemoryJournal, OntologyAgent,
)

agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
candidate = agent.ontology.propose(
    ALICE, vocabulary(), ROUTES, source="charter", span="section 1", valid_from=JAN
)
agent.ontology.approve(ADMIN, candidate)
client = Seocho(ontology_agent=agent, workspace_id="alpha", user_id="alice",
                agent_id="analyst", session_id="one")
fact = FactInput("CEO_OF", "target", "Acme", "directory", "row 1", "first", JAN)
written = client.add("Alex", fact=fact)
agent.sync("alpha")
answer = client.ask_response(Q, evidence=EvidenceQuery())
assert answer.response == "Alex"
receipt_id = answer.answer_envelope["evidence_bundle"]["answer_id"]
assert client.ask(Q, evidence=EvidenceQuery(reference=receipt_id)) == "Alex"
```

The request ID deduplicates retries within a workspace, subject, agent and
session. Save the returned sequence to reconstruct what was known then.
A receipt ID may travel to another authorized reader. It grants no permission.
The reader must ask the same scoped question with the reference and satisfy
current access, vocabulary and evidence checks, even on a historical read.
For a correction use a new request ID and explicitly list replaced revisions.

### Reusing PostgreSQL connections in an SDK host

`PostgresJournal(dsn)` opens a new connection per outer transaction. A
long-lived synchronous host with the `postgres` extra can instead share one
bounded pool inside a process. It checks connection health on checkout.
Create it after forking and drain all workers
before leaving the context. A journal retained after exit has a closed pool.

```python
from seocho.memory.agent import DozerGraph, OntologyAgent, PostgresJournal

with PostgresJournal.pooled(dsn, min_size=1, max_size=4, timeout=5) as journal:
    journal.install()
    agent = OntologyAgent(journal, DozerGraph(driver), access)
    serve(agent)  # Application callback that returns after its workers stop
```

Size the total across processes against the database connection limit.
The timeout (default 30 seconds) applies separately to initial pool readiness
and connection checkout. With `min_size=0`, opening the pool does not
verify database connectivity. Each outer
transaction checks out a connection, sets the local search path, acquires
the workspace lock and returns the connection after commit or rollback.
Nested operations in the same workspace share that transaction. A receipt
check can use different connections before and after graph access. Keep
model calls outside transactions.

`sync()` holds both the connection and the workspace lock during graph
writes. If writes stall and occupy the pool, even an unrelated workspace
can time out waiting for a connection. Bound graph operations at the driver
and set PostgreSQL lock and statement timeouts as needed. Consider separate
pools for projection workers and readers with a combined connection budget.
They still share the database and workspace locks. A checkout timeout does
not stop an active write or retry a failed transaction. The example server
still uses direct connections.

### Isolated service

Run `python -m examples.agent_memory.live` on Linux from a source checkout
with the dev and postgres extras installed and Docker images
`postgres:16` and `graphstack/dozerdb:5.26.3.0` already available locally.
It creates disposable services on random loopback ports, checks a restart,
moves a note, reissues and corrects a claim, revokes access, tests expiry
and removes its two containers. Empty graph warnings can occur before
the first successful projection. Keep Python assertions enabled.

To run a dedicated host, set `SEOCHO_POSTGRES_DSN` for a dedicated database,
`DOZERDB_URI`, `DOZERDB_USER` and `DOZERDB_PASSWORD` for an isolated default
graph, `SEOCHO_AUTH_MODE=token`, a private high-entropy `SEOCHO_AUTH_SECRET`
and `SEOCHO_ONTOLOGY_GRANTS` pointing to a host-owned JSON file. Start one
worker with `uvicorn runtime.ontology_agent_server:create_app --factory --host 127.0.0.1`.
The host installs the agent tables in `seocho_ontology_agent` and polls up
to 100 events per configured workspace per pass. Failed updates stay pending.
Keep a grant for each workspace until queued archives have drained.

A minimal reader grant looks like this.

```json
[{"workspace_id":"alpha","subject":"reader","agent_id":"audit","session_id":"one",
  "version":"policy-1","sources":["charter","directory"]}]
```

Issue a short-lived bearer with `runtime.identity.issue_token` on the trusted
server using the four matching identity fields and a role with
`manage_memories`. Pass a `requests.Session` with its Authorization header to
`Seocho.remote(url, workspace_id="alpha", session=session)`. The host checks
signed claims against the file. Replace that file atomically. An unreadable
file, malformed row or duplicate identity blocks access. Grant `write`,
`propose`, `review` and `notes` only as needed. Use distinct subjects for
authors and reviewers. Rotate the policy version on access changes and never
reuse retired session IDs or versions.

With `notes`, use POST `/api/ontology-agent/note` with a `value`, or send
an empty string to clear. Read with GET `/api/ontology-agent/context`.
To move the note, add `"resume_from":["one"]` to the receiving session
and POST `{"previous_session":"one"}` to `/api/ontology-agent/resume` as
the recipient. Both grants must allow notes with the same workspace,
subject, agent, policy version and source set. The target must be empty.
Remove the transfer permission after use. Neither reading nor moving
extends the default 30-minute lifetime. The host retains up to 1,024 notes
per workspace in a separate PostgreSQL table and periodically purges expired
rows. The in-process default holds 1,024 notes in total. A note can fill
`@focus` in a registered question. A separate approved fact or metric
must still support the answer. Keep backups and logs under host control.
