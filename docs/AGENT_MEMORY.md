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

## Check an approval before a tool acts

An order can still go north after the evidence for the original dispatch
has been withdrawn. For applications that approve a job **on specific
grounds**, a replacement justification requires a fresh job. If one of
the original justifications still holds, an unrelated revision need not
cancel the job.

From a source checkout, run the [loopback example](../examples/agent_memory/revocation/)
and open the new HTML file. Omit the flag for JSON on stdout.

```bash
uv run --locked --python 3.12 python -m examples.agent_memory.revocation --html dispatch.html
```

In **Same region, new approval**, compare VALUE with PROOF. VALUE lets
the old job through alongside the new one. PROOF admits only the new job.
Select **signature** and **destination** to keep one original pair.
The revision check blocks the old job even though that pair survives.
Then try **Late evidence notice**. The tool commits before learning about
the withdrawal. Later publication cannot undo the effect.

The page selects recorded scenarios. An in-memory ontology agent provides
a supported answer. A local HTTP process stores snapshots, tickets and
effects in temporary SQLite tables. The job list comes from reading the
effects table after delivery. No model, API key or external service is needed.

### Use the check in a host application

```python
from seocho.memory.agent import EvidenceApproval

# The host supplies the supported answer and trusted snapshots.
approval = EvidenceApproval(
    answer,
    approved_snapshot,
    (frozenset({"scan@1", "location@1"}), frozenset({"signature@1", "destination@1"})),
)
# Check inside the transaction that records a first effect.
allowed = approval.allows(current_snapshot)
```

Build each `EvidenceSnapshot` from trusted state. Bind the scope, action,
resource, grant generation, value, versioned fact IDs, permission flag and
conflict flag. The host determines which combinations justify the answer.
The receipt identifies the read, but cannot authenticate that mapping or
establish who approved the action. Never accept a policy, snapshot or
approval from the worker. Give a replacement fact and a restored grant
fresh identifiers, even when their text is unchanged.

Approval construction rejects unsupported or mismatched answers and
incomplete initial evidence. Rechecking requires the same scoped action,
an active matching grant, an unconflicted matching value and at least one
complete original set. Combining fragments of different sets fails.
Choose another policy if the application permits substituting new evidence.

The check is opt-in and does not change ordinary reads. It cannot close
a race between checking and acting. The recipient must bind each ticket
to a unique job, serialize snapshot changes with the first effect, and
return the previous receipt on retry. The [example recipient](../examples/agent_memory/revocation/recipient.py)
uses a single SQLite transaction for that local boundary. A remote system
needs its own delivery, authorization and recovery protocol.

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
engine. The [Auto Ontology examples](https://github.com/tteon/seocho/blob/main/examples/auto_ontology/README.md)
show optional host integrations. The import audit reads metadata. The
separate metric adapter implements `MetricPlugin` for `OntologyAgent`.
The SDK does not register a plugin inside Auto Ontology.

### Reuse an approved path across agents

A dispatcher asks for deliveries by pickup region. Another agent needs the
same definition tomorrow, after shipments have arrived. Store the reviewed
path and its evidence in the existing SQL handoff. Run the aggregate again
with the new reader's permissions and current rows.

By default, `Registry.bind` ties a plan to the entire projected Auto Ontology
catalog. For independent reviews, build a narrow registry for each path.
Pass `reviewed_definitions` with a current, host-verified revision for **every**
role in that registry. This binds the plan to its workspace, dataset, database,
roles, declared keys and semantic evidence, selected table terms, report fields,
aggregates and revision references. Changing an unrelated join can then leave
the plan usable. A change to any selected table term still expires the registry.
Switching modes requires a new review.

The host owns the mapping between each definition and its source. Include
changes in meaning, applicable conditions and revocations in the revision or
withhold the report when no current evidence is available. A content digest
alone cannot distinguish a change followed by a rollback. Use a monotonic
source revision if that distinction matters. Source refresh and PostgreSQL
reads have independent consistency boundaries.

The [pickup adapter](https://github.com/tteon/seocho/blob/main/examples/auto_ontology/reviewed_pickup.py)
illustrates the optional DataHub boundary. A local reviewer can also supply
versioned definitions directly. A model can suggest a role. Only the host can
confirm a report. Revoking a report requires withdrawing its handoff and
refreshing the offered menu. A menu containing any unavailable report hides
the entire tool until rebuilt.

## Evaluation

Use a fixed source history and pair every test with an out-of-scope,
superseded or ambiguous case. Report unsupported answers, stale answers,
incorrect abstentions, cross-scope disclosures and evidence coverage
separately. Track prompt tokens and calls alongside answer correctness.
See the [Graph-RAG handoff](GRAPH_RAG_AGENT_HANDOFF_SPEC.md) and
[experiment guide](EXPERIMENT_PLATFORM.md).

## Remembering the ontology

From the SEOCHO main checkout, run
`uv run --locked --python 3.12 python -m examples.agent_memory.ontology_demo`.
The examples and the `runtime/` deployment shell live in the repository.
The SDK wheel alone cannot start the server or issue its tokens.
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
