# Review a memory-guided query

“Who leads Acme?” can return a plausible name even when the selected relationship is FOUNDED. This offline example shows which evidence reached the planner and lets a reviewer suggest CEO_OF instead.

From a source checkout, generate an HTML file with a new name.

```sh
uv run python -m examples.agent_memory.review_graph review.html
```

Open the file locally. Select SQL, compare Founder with Chief executive and download the proposal. Use the downloaded path below.

```sh
uv run python -m examples.agent_memory.review_graph --replay seocho-proposal.json
```

The fixed SQLite fixture returns Morgan for the founder and Alex for the executive. The Cypher branch validates a registered plan against the role constraint and displays a preview. It does not connect to a live database. The question uses an approved vocabulary and an in-memory graph. Agent handoffs and incorrect selections are scripted. The example does not train a model or change production memory.

## Connect your own host

Use the existing authenticated memory service with the caller's scope. With a DozerGraph-backed OntologyAgent, the normal fact lookup checks the projection before returning evidence. Pass the authorized answer to the graph. Keep raw result rows and credentials outside the export.

```python
from pathlib import Path
from seocho.dashboard.lineage import ReviewGraph

graph = ReviewGraph(scope.workspace_id, exchange.run_id)
graph.exchange(exchange)
graph.memory("lookup", agent.ask(scope, question))
graph.link("lookup", "agent:" + exchange.recipient_agent_id, "grounds")
graph.query("candidate", "Cypher", safe_previews, chosen_id, pin=approved_version)
graph.link("agent:" + exchange.recipient_agent_id, "candidate", "proposes")
keys = graph.context("candidate", direction="upstream", hops=3)
graph.write(Path("review.html"))
```

Use only observed links. Repeated agent names share a node, so cycles describe potential reachability. Use distinct event nodes with explicit parents for per-attempt chronology. The SDK limits a graph to 150 nodes and 400 links. Narrow the input if the graph is too large. Select a direction, hop budget and optional relation names at inspection time. The selection traverses the recorded graph and does not run model-generated code.

Call `node, choice, note = graph.review(draft)` on a trusted reconstruction. It rejects mismatched snapshots and unknown plan IDs. A snapshot is a freshness check, not proof of identity. Treat notes as untrusted. Recheck the current grant, registered plan and binding before any execution or release. Keep durable changes in the existing proposal and independent approval workflow. Never execute text from the file.

## Inspect an existing JSONL trace

```sh
seocho traces --path traces/seocho.jsonl --graph-out run.html \
  --graph-workspace my-workspace --graph-trace LOCAL_TRACE_ID
```

Use the local metadata trace ID. Only spans with a span ID and matching explicit workspace ID or SEOCHO workspace hash appear. A linked remote ID alone cannot establish scope. Exchange spans expose sender, recipient and message type. Parent links need both endpoints. Raw prompts, rows and inferred memory reads are omitted. Name, tag and time filters still apply. Export uses every matching span before console sorting and display limits.

Both paths create a private standalone HTML file. Labels, agent identifiers, plan previews and notes may be sensitive. Supply only material authorized for the intended reviewer. Hashed references may be linkable. Store and remove exports under your local retention policy.

## Compare a derived country with the original lookup

A retailer calls the buyer's region the *book market*. In this synthetic example,
the original glossary assigns it to the recipient. A steward corrects the role
before the host builds a shortcut.

```sh
uv run python -m examples.agent_memory.derived_region --graph region.html
```

Open the file and select the proof at the end of each path to compare the SQL
and the ordered IDs. The two lookups should return the same complete witness.

| Lookup | Relationships followed |
| --- | --- |
| Approved | Order → buyer → office → city → country → region |
| Projected | Order proof → country → region |

The projection stores party, office, city and country IDs per order and role.
Its primary key represents the original order. The final region is still read
from the country. Reducing the number of joins moves work into a separate build
and costs storage. It does not guarantee lower latency.

The example uses a private SQLite connection on one thread. A write, schema
change or new vocabulary pin sends reads back through the full path until
refresh. The host checks access on either path. For a shared store, use a
transactionally consistent source revision and invalidate affected proofs on
changes. SQLite connection counters cannot detect writes from other clients.
The compiler requires functional links. A missing intermediate ID blocks
projection, and a many-to-many relationship would need a different design.

## Infer the handover region when the site link is missing

Where was order 7 handed to its recipient? The parcel log has no handover
site, so the country and region cannot be reached through that log. An
independent scanner log includes both dispatch and recipient handover.
The example starts with the missing link. It builds no shortcut table.

```sh
uv run python -m examples.agent_memory.handover_region --graph handover.html
```

Open **Missing site / scan** to inspect the receipt and the SQL. Compare it
with **Missing site / site**. The same question has two possible proofs.

| Evidence | Path |
| --- | --- |
| Parcel log | Order → parcel → handover → site → country → region |
| Scanner log | Order ← FOR_ORDER – scan – DEVICE_IN → region |

For this fixture, an order has one final handover. A steward approves
a rule that the recipient and device are together at that event. Only a
verified, unrevoked, in-person recipient handover qualifies. The rule
infers `DELIVERED_IN(order, region)` for this question without asserting
a site, country or durable edge. It cannot answer where the order was
dispatched. Two qualifying scans block the answer even if they agree.

The SDK checks the approved metric and reads the scan path again for
freshness. The separate offline comparison also reads the parcel log.

| Comparison | Meaning |
| --- | --- |
| INFERRED | Only the scan supports the region. |
| AGREEMENT | Both paths reach the same region. |
| HOLD | The scan proof failed or the two regions disagree. |

Try changing the device region while the site is known. The scan alone
will follow the device. Only the comparison catches the discrepancy.
The two-hop count describes one scan proof. It excludes the freshness
read and the comparison. The example assumes trusted event flags and a
private, single-workspace SQLite fixture. A mislabeled scan can still give
a wrong answer. Split deliveries require a different rule.
