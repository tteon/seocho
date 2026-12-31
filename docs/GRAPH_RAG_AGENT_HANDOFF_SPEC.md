# SEOCHO Graph-RAG Agent Handoff Spec

Date: 2026-04-09
Status: Active design brief

Use the declared ontology to choose a semantic profile. A database name
only locates storage. Profile priorities may reorder requested relationships
within the permitted set. A storage alias cannot opt a user into
a specialist prompt. The [module guide](ONTOLOGY_MODULES.md) describes
how to prepare a reviewed schema before extraction and retrieval.

Use it when redesigning or extending:

- `extraction/semantic_query_flow.py`
- `runtime/public_memory_api.py`
- `extraction/memory_service.py`
- answer grounding contracts in the memory-first SDK and runtime APIs

## Why This Brief Exists

SEOCHO already has the right building blocks:

- runtime raw ingest
- graph-aware memory APIs
- fulltext-first semantic resolution
- vocabulary and ontology hint layers
- debate and semantic answer paths

The remaining risk is familiar: graph retrieval can look good in traces while
the final answer still behaves like broad text retrieval with graph-flavored
hints.

The design target is therefore not "more graph metadata."

The design target is:

`question intent -> required slots -> selected subgraph -> evidence bundle -> grounded answer`

## Core Design Position

Treat the graph as the answer substrate, not as a weak reranking hint.

A graph-grounded SEOCHO answer is successful only when the runtime can:

1. infer the question intent
2. identify the required relation paths and answer slots for that intent
3. retrieve the specific subgraph that fills those slots
4. serialize the result into an inspectable evidence bundle
5. answer from that bundle while naming what is still missing

If the runtime only finds a broadly relevant neighborhood and then falls back to
nearby text, it is not yet solving the right problem.

## SEOCHO Requirements

### 1. Intent-First Retrieval

Every semantic answer path should map the question to a lightweight
`intent_id` with:

- `required_relations`
- `required_entity_types`
- `focus_slots`

The initial catalog can stay small and deterministic. Prefer:

- rule-based intent hints
- ontology/vocabulary-aware keyword triggers
- narrow prompt-assisted intent mapping only when rules are insufficient

Do not build a large router taxonomy before the minimal causal path works.

### 2. Evidence Bundle Contract

The retrieval layer should emit a compact internal bundle instead of only raw
candidate nodes or edge IDs.

Recommended fields:

- `intent_id`
- `candidate_entities`
- `selected_triples`
- `slot_fills`
- `missing_slots`
- `provenance`
- `confidence`
- `database` or `graph_id`

This bundle should be diffable, traceable, and suitable for API/debug payloads.

### 3. Missing Information Must Stay Visible

The answerer must not silently fill missing slots from nearby but ungrounded
text.

If required slots are absent:

- answer only from grounded fields
- name the missing slots
- avoid hallucinated slot completion

Conservative incompleteness is better than fluent fabrication.

### 3a. Preserve the role of a parameter

In the structured engine, only unambiguous node names are eligible for
canonicalization. For example, given `a.name = $who AND r.currency = $cur`,
the resolver can map `atlas` to `Atlas`. It must preserve `USD` even when the
same workspace contains an account named `USD Exchange`.

The current recognizer covers simple node maps and direct `name` equality
and list membership tests. A parameter also used as a code, or used in
a query with variable rebinding, keeps its input value. An alias can
therefore miss in more complex queries. This step does not grant access or
replace query validation.

### 3b. Graph-CoT Agent Lane Stays Typed

When the semantic query surface runs with `query_mode="graph_cot"`, keep the
answering lane explicit:

`SemanticLayer -> QuerySupervisorAgent -> Text2CypherAgent -> AnswerGenerationAgent -> AnswerGuardrailAgent -> Finalize`

Recommended artifact chain:

- `GraphCoTQuestionFrame`
- `SupervisorDirective`
- `QueryEvidencePacket`
- `AnswerDraft`
- `GuardrailVerdict`

The answer guardrail may use ontology checks and model suspicion to revise or
refuse, but that suspicion must stay evidence-negative only: it can flag a leap
or ask for abstention, never invent a missing fact.

### 3c. Multi-Agent Swarms Assemble Evidence, Not Prose

When several specialists are required, route by required answer slots and run
the smallest authorized coalition. Every specialist must declare the slots it
can fill and return typed evidence with provenance. Filter protected evidence,
surface conflicts, and preserve specialist failures before synthesis.

The swarm output is one evidence bundle. Independent answer debate is a
separate mode and must not be used merely to increase agent count. A partial
coalition result must retain `missing_slots` and may not be rewritten as a
complete answer.

### 4. Quality Signals Must Change Evidence Selection

Keep quality-aware logic only when it changes one of:

- edge inclusion
- edge ranking
- slot confidence
- abstention behavior

If a quality flag does not alter the chosen bundle, it is reporting metadata,
not answer-layer logic.

### 5. Fair Evaluation Keeps The Answerer Fixed

When comparing:

- question-only
- reference-only
- graph-grounded

keep the following fixed:

- answer model
- answer instruction
- output style
- context budget

Only the evidence source should change.

### 6. Failure States Must Be Inspectable

Runtime artifacts should make it obvious whether the miss came from:

- wrong intent
- wrong entity resolution
- missing required relations
- missing entity types
- partial slot fill
- low-confidence support
- abstained answer

This is required for honest evaluation and triage.

### 7. Prompt Optimization Must Emit A Receipt

The context composer should emit a content-free `PromptAssemblyReceipt` that
shows candidate/selected section counts, token estimates, token budget,
compression ratio, stable-prefix identity, evidence/provenance counts, and
bounded exclusion reasons. Attach only its aggregate trace attributes to the
`context.assemble` span; keep prompt text and model reasoning out of telemetry.
See `docs/PROMPT_OPTIMIZATION_OBSERVABILITY.md`.

## Target Runtime Mapping

### Semantic Layer

Primary owner: `extraction/semantic_query_flow.py`

Add or expose:

- lightweight `IntentSpec`
- question-to-intent mapping
- slot-aware evidence selection
- explicit `missing_slots`

### Memory Service And Public API

Primary owners:

- `extraction/memory_service.py`
- `runtime/public_memory_api.py`

Expose enough grounding detail to inspect:

- which graph or database answered
- which memories or triples supported the answer
- which slots remained unresolved

### SDK And Typed Payloads

Primary owners:

- `seocho/types.py`
- `seocho/client.py`

Prefer typed evidence-bundle fields over opaque nested dicts where the public
contract needs to surface answer grounding.

## Anti-Patterns To Avoid

Do not drift into these patterns:

1. "Some relevant graph edges exist, so coverage is good."
2. "Graph evidence nudged sentence selection, so this counts as graph QA."
3. "Quality-aware logic exists in code, therefore it matters."
4. "A larger multi-agent architecture will solve slot-missing failures."
5. "Ontology-specific extraction is worse because a coarse proxy metric says so."

## Staged Implementation Plan

### Stage 1. Intent And Slot Contract

- add a small `intent_id` catalog for common memory and graph queries
- define `required_relations`, `required_entity_types`, and `focus_slots`
- keep the first implementation deterministic and auditable

### Stage 2. Evidence Bundle Selection

- rank candidate evidence by slot completion, not only local relevance
- emit `selected_triples`, `slot_fills`, `missing_slots`, and provenance
- make quality metadata affect ranking or abstention explicitly

### Stage 3. Grounded Answer Synthesis

- synthesize answers from the evidence bundle first
- keep text snippets as secondary support, not hidden primary evidence
- surface missing slots in the response contract

### Stage 4. Evaluation And Tracing

- keep answer-layer comparisons fair by fixing the answerer
- add trace fields that explain intent selection, slot fill, and abstention
- prefer small manual gold or answer-slot reviews over coarse proxy-only claims

## Acceptance Criteria

Treat a Graph-RAG change as acceptable only when it can show:

1. how the runtime infers `intent_id`
2. which slots and relations are required for that intent
3. which evidence filled those slots
4. which slots remained missing
5. how the final answer stayed grounded in that bundle

## Shared semantic implementation ownership

SDK query helpers own ontology hints, profile selection, vocabulary aliases and
artifact reads; extraction exposes compatibility adapters (ADR-0234). Prompt
composition and constraint slices share pure SHACL candidate merging. This
refactor preserves intent, required slots, provenance, insufficiency and existing
ranking behavior; it is not new answer-quality evidence.

### Native ranking compatibility

Ontology grounding can score a query against its candidate vectors through
the optional Rust extension. The caller still owns filtering, the embedding
model and the lifetime of the per-scorer cache. Keep that cache within one
authorized scope. Empty labels score zero. An invalid vector width raises an
error before ranking. Python-only installations keep their local cosine
calculation. Custom scorers retain their pairwise contract.

For consumers combining lexical and semantic results, the Rust query library
accepts candidate indices relative to one already filtered list. It gives
exact phrases priority, then combines one-based ranks with offset ten.
Lexical order and input order break ties. A missing vector contributes no
vote. These indices expire with the request and are never persistent IDs.

### Compile a reviewed single-hop aggregate

A caller resolves the definition and version against an authorized catalog.
It passes the matching binding file to the Rust command. The interpreter
supplies only a role, an entity name and all required string filters alongside
the definition reference. For example, from the Rust workspace run

```sh
echo '{"definition_id":"volume","version":"1.0.0","role":"sender","entity":"Atlas","filters":{"currency":"USD","status":"settled"}}' |
  cargo run --locked -q -p seocho-query --bin seocho-compile -- crates/seocho-query/tests/volume.json
```

The returned query anchors Atlas on the source account. Selecting recipient
anchors it on the destination. Every matched edge contributes once. The
executor must bind the authenticated workspace on both nodes and the edge,
supply a positive result limit and recheck the definition before release.
A result limit cannot bound the cost of the aggregation. Require unique
entity names per workspace or resolve ambiguity before calling this compiler.

The CLI accepts up to 64 KiB per input and produces no query on invalid
bindings, unknown fields, stale references or missing filters. A caller
must request clarification on a missing role or ambiguous definition.
The only metrics are an edge count and a sum over an approved edge
property. SQL expressions, catalog discovery, natural language interpretation
and database calls stay outside the compiler.

### Execute a reviewed read with neo4rs

The optional `seocho-graph` Rust client consumes the same selection and
binding as `seocho-compile`. It prepares a scoped aggregate and sends the
parameters over Bolt. The application can reuse a neo4rs pool and set the
client wait budget on each call. The existing projection daemon keeps
ownership of writes and its original driver.

For a local test, provide `SEOCHO_GRAPH_PORT`, `SEOCHO_GRAPH_DATABASE`,
`SEOCHO_GRAPH_USER`, `SEOCHO_GRAPH_PASSWORD` and `SEOCHO_WORKSPACE_ID`
through the trusted host environment. Use a dedicated read-only account.
The standalone client accepts loopback connections only. With two settled
USD transfers of 70 from Atlas and one of 30 to Atlas in that workspace,
run this example from the Rust workspace.

```sh
echo '{"definition_id":"volume","version":"1.0.0","role":"recipient","entity":"Atlas","filters":{"currency":"USD","status":"settled"}}' |
  cargo run --locked -q -p seocho-graph -- crates/seocho-query/tests/volume.json
```

The expected output is `{"total":30}`. Changing the role to `sender`
returns `{"total":140}`. The reader checks the anchor and the aggregate
in the same query. It collects at most two anchors to detect ambiguity.
These nonzero exits leave stdout empty.

| Code | Next action |
| --- | --- |
| `unknown_entity` | Resolve the canonical entity in the authorized workspace. |
| `ambiguous_entity` | Ask which entity the user means. |
| `no_matching_edges` | Verify filters and source completeness before considering a zero. |
| `missing_value` | Obtain the missing measure before summing. |

One matched edge carrying an integer amount of zero still returns zero.
A closed ledger may justify a zero even without edges. Callers must
establish that coverage separately. The standalone compiler retains
its original query shape for hosts that already perform their own checks.
Use integer amounts in an approved unit. Other result types fail the read. The ten-second client wait limit on execution does
not guarantee cancellation at the server. Configure server limits too.
Recheck access and source freshness before using a result in an answer.

## Scoped aggregate routing

Use `seocho_graph::routing` in a long-running Rust host when one reviewed
sum or edge count spans disjoint facts. Continue using `Aggregate` for a
single workspace. Cross-partition paths, distinct counts, averages and
unreviewed Cypher are outside this API. See [ADR-0247](decisions/ADR-0247-scoped-aggregate-routing.md).

1. Allocate one `Pool` per canonical instance and database. Reuse its
   `Arc` across routers and give each authenticated caller a shared
   `CallerLimit`. The host owns authentication, endpoint identity,
   database aliases, read-only credentials and connection caps.
2. Pin an approved `Binding`, unit and immutable snapshot in a `Manifest`.
   Each `Shard` owns a workspace and one or more equivalent replica pools.
   Verify entity identity and disjointness upstream. Each shard must
   have one matching anchor and complete, nonempty coverage. Compare
   against independent required IDs in `Router::new`. A missing required
   shard fails construction. The limit is 64 shards.
3. Pass a model's typed `Selection`, one time budget and a fast synchronous
   authorization callback to `execute`. Validate the entire target against
   current grants and trusted snapshot metadata at planning, dispatch and
   publication. Keep snapshot data immutable throughout. The router cannot
   create a transaction spanning servers or preempt a blocking callback.
4. Publish only a successful report. Each part records its shard, target,
   unit, definition and version. Keep this internal routing provenance
   within the trust boundary. Use a fresh manifest on a catalog change.

| Operator decision | Behavior |
| --- | --- |
| Default | Sequential statements, one per required shard. |
| `scheduling(2, false)` | Up to two concurrent statements for this request. |
| `scheduling(2, true)` | Batch up to eight same-pool workspaces per statement when their count exceeds two or the observed free slots. Requires Cypher variable scope clauses. |
| More than one approved copy | Pick the most free statement slots, breaking ties in declaration order. No failover to another replica during a read. |
| Caller at capacity | Return `Busy` before planning. Pool waits instead share the request deadline. |

Free slots are a scheduling hint. The semaphore bounds client statements.
One batch can still perform eight traversals. Each statement reports
routing queue time and driver time including checkout, retries and
consumption. Configure a database transaction timeout. A caller deadline
cannot guarantee immediate cancellation of server work. CPU contention,
memory isolation and cross-process admission require deployment controls.

### Reproduce the live routing test

Use four disposable local DozerDB instances. The checked-in test reads
only loopback endpoints. Set `PORT_shared`, `PORT_multi`, `PORT_left`,
`PORT_right` and matching `KEY_*` secrets for their temporary `neo4j`
accounts. On the multi instance create an empty `east` database and wait
until online. Leave database `absent` and workspace `missing` undefined.

Run [pages.cypher](../rust/crates/seocho-graph/tests/pages.cypher) once
per workspace in an empty fixture. For each side use both `n=32` and
`n=2048`. Supply `ws` as the side followed by n, such as `a32`. Set
`factor=1` on side a and `factor=2` on side b.

| Instance | Database | Sides |
| --- | --- | --- |
| shared | neo4j | a and b |
| multi | neo4j | a |
| multi | east | b |
| left | neo4j | a |
| right | neo4j | b |

From `rust/`, run `cargo test --locked -p seocho-graph --test routing -- --ignored`.
For each layout, check both sizes under sequential, batch-enabled sequential
and batch-enabled parallel scheduling. Expected sums are 1,584 and
6,294,528. Each workspace includes six decoys. The test also checks an
empty workspace, revoked publication grant, missing database and reuse
after failure. This is a correctness fixture. It cannot establish a
production throughput threshold or tenant isolation.

## Opt-in reviewed fact handoff

For a registered question, pass the answer ID to the next agent and
ask the question again with `EvidenceQuery(reference=...)`. The new caller
must independently satisfy current source grants. The review path checks
the vocabulary, directed slot, graph revision and authorization before
issuing a new receipt. A replacement invalidates the previous reference
even if the value stays equal. Treat empty responses as a stop signal.
Read the envelope status before retrying a stale projection. See the
[client and isolated service](AGENT_MEMORY.md#using-the-client).

## Infer a relationship and check alternatives

Try `uv run --locked python examples/reviewed_inference.py` from this
checkout. Ticket 5 belongs to a requester based in East. West handles
the ticket. The [example](../examples/reviewed_inference.py) prints the
requester's office, the path through person 14 and a counterexample to
equating the two offices.

### Answer a registered question

1. Build a host-owned `semantic_layer.inference.Program` from verified
   identities, directed single-column `Edge` definitions and named pairs
   of relations. Check a current imported model against the reviewed
   ontology, including cardinalities and endpoint types. Preserve the
   original names if conversion loses them. See the
   [import audit](#check-imported-ossie-roles-before-report-lookup).
2. Use `program.resolve(relation).metric` as the metric ID in a
   source-anchored `Binding`. Have another principal review the ontology
   and questions. Configure `InferenceMetric` with that workspace,
   dataset, source, vocabulary pin, approved routes and policy. The
   service supplies the request. Never take these objects from an LLM.
3. In the host snapshot callback, check model and row access, supply
   the current program and a caller-scoped PostgreSQL read-only
   repeatable-read or serializable transaction. Use one source covering
   **all** projected IDs, including intermediate identities. Apply tenant
   isolation, timeouts and least privilege in the host. SQLite supports
   offline examples with a query-only transaction and primary-key checks.
   PostgreSQL additionally checks validated foreign keys in `public`.
4. The metric projects the anchor and one target ID per step, up to
   seven steps. Table repetition, cycles, missing roles, broken chains,
   ambiguous identities and incomplete proofs stop the answer. Query
   failures propagate to the host. Unsupported lookups never retry a
   different path. Only integer, text and canonical UUID keys are in scope.

The path fingerprint covers the ordered role names, physical keys and
typed identities. Reordering declarations and editing descriptions alone
leave it unchanged. A changed join key can resolve under the same name.
The approved metric will abstain until the host reviews the new binding.
The vocabulary pin is a separate guard. Rebuild the adapter on a new pin.
A verified report may also use `path.field(source)` with its matching
current catalog. This helper alone grants no execution rights.

Each supported answer carries a bounded proof with percent-encoded
components. Replay rechecks the result on a fresh snapshot. The revision
includes intermediate IDs, even if two paths end at the same value.
Protect receipts like source data. This API provides current evidence,
with no historical database snapshot or cross-system transaction.

### Test a candidate offline

Feed `semantic_layer.path_audit.find_alternatives` one authorized slice
of directed `(source_id, role, target_id)` assertions. The role identifies
the endpoint tables. Search includes longer paths. Scope facts to the
same tenant, model and data revision first. A slice exceeding 4,096
assertions, 4,096 traversals or the depth limit raises `Clarify`.
Use `audit_paths` to compare two named paths to the same table.

| Status | Reviewer action |
|---|---|
| `counterexample` | Keep the two roles separate. Inspect the diverging edges. |
| `nonfunctional` | Check conflicting assertions before using this relationship. |
| `unknown` | Check coverage or permissions. Missing evidence cannot establish equality. |
| `agreement` | Record agreement for this entity only. Continue testing other entities. |

Candidates, witnesses and intermediate IDs remain local to the authorized
reviewer. No function automatically installs a rule or changes a stored fact.

## Reuse a reviewed SQL report

Run `uv run python examples/verified_report.py`. An analyst counts shipped
items by the region of each small origin site. A reviewer confirms the
relationship path, shipment identity, unit, filters and ordered output.
An assistant changes just the year. The example prints 200 for 2024
and 30 for 2025 using a local SQLite snapshot.

Use `seocho.semantic_layer.sql_router.Router.run` with an authenticated
scope, authorized connection, immutable dataset catalog and independently
specified output names and types. The host picks exactly one input.

| Request | Work done | Model calls | Logical receipt checks |
| --- | --- | ---: | ---: |
| `plan` | Compile an explicit host plan | 0 | 0 |
| `lookup` | Resolve each column through its own relationship path | 0 | 0 |
| `previous` with optional `changes` | Read, verify, compile, execute and recheck | 0 | 2 |
| `menu` | Validate 2–8 alternatives and request one index | At most 1 | 0 |

This is a typed interface. The host resolves intent, approves every plan
and edit, and provides the output independently of model suggestions.
Never downgrade a failed reference to a direct plan. Never accept plans,
catalogs, SQL, receipts or credentials from untrusted clients.

### Bind a column to a role

Use `report_paths.Lookup` only with a trusted, versioned dataset. For
example, `Column("customers", "region", ("buyer",))` pins buyer region.
Bind the segment filter separately. Leaving a path unspecified requires a
unique directed simple path from the fact table, even if an alternative
is longer. A literal empty path specifies the fact itself. Discovery
stops on ambiguity, an incomplete search beyond eight edges or more than
4,096 edge examinations per lookup. Discovery also refuses indexes above
4,096 edges. Fact and explicitly bound columns skip the index build.
Explicit routes still need an exact
catalog field and the compiler checks the keys.

Pass `required_filters=("year", "segment")` to require both names on
each candidate and on a revised plan. The host authorizes filter values
and the database enforces access restrictions.

### Check imported Ossie roles before report lookup

When both buyer and billing customer point at the same table, a table
pair cannot tell an agent which region to group by. Keep the original
Ossie source, the native conversion and the matching Auto Ontology
(AO) export. The host owns these authorized inputs. Never let a model
supply the documents, approval, scope or connection.

Run the [offline example](https://github.com/tteon/seocho/blob/main/examples/audit_ossie_import.py) in an AO
environment with SEOCHO, PyYAML and the NVIDIA Ossie converter installed.
Use trusted, bounded local files. Treat the output as private schema data.

```sh
python examples/audit_ossie_import.py AutoOntologyTPCH.yaml OrderLineItem Nation nation_name
```

The [Apache fixture](https://github.com/apache/ossie-converters/blob/ba8c7b8eb9be74f46a75c0389f2057f463e7eeb6/ontology/tests/fixtures/specs/AutoOntologyTPCH.yaml)
has three routes through customer, supplier or part supplier. Expect
`AMBIGUOUS_PATH` and no selection. Add `--exported export.yaml` to compare
an AO native export. This example makes no database connection. It cannot
verify foreign keys or authorize a report.

For a bundle, convert the sole embedded semantic model and keep its
EntityType mappings separately. For a plain semantic model use AO Term
names. Supply validated native documents as
`AutoOntologyModelDocument.model_validate(...).model_dump(mode="json")`
so AO applies defaults. Each term must represent one qualified table.
The audit supports pass-through identifiers, ordered entity keys,
ManyToOne and reversed OneToMany roles. Invalid identities or unsupported
models raise `Clarify`. Metadata comparison ignores generated IDs and
descriptive text. It covers represented tables, keys, term attributes,
grouped joins, physical FK pairs and semantic FK eligibility, method and
verification. It cannot detect data changes.

On a single authorized, stable, read-only PostgreSQL transaction with
a trusted search path, use the actual data catalog and the host's
independently approved `verified_sql.Dataset`. The host supplies
`workspace_id`, `dataset_id` and a revision that changes with data,
permissions or meaning. Here the approved catalog names two roles
`buyer` and `bill_to`. The host has confirmed buyer for this grouping.

```python
from seocho.semantic_layer.ossie_import import Binding, ImportAudit, Reference
from seocho.semantic_layer.report_paths import Lookup

audit = ImportAudit(
    source, converted, exported=exported, db=db,
    workspace_id=data.workspace_id, dataset_id=data.dataset_id,
    revision=data.catalog.version,
)
group = Reference("sales/group/0", "orders", "customers", "region")
finding = audit.inspect(group)
# Persist this pair only upon explicit host approval for this occurrence.
pin = Binding(finding.fingerprint, ("buyer",))
column = audit.report_column(data, group, pin)
lookup = Lookup(data.catalog.version, (column,), metric="revenue", unit="USD")
report = router.run(scope, db, data, expected, lookup=lookup, required_filters=())
```

Use the existing router with the same transaction and independent output
contract. The example assumes no required filters. When filters are
required, inspect each filter separately and add it to the lookup.
On later requests rebuild the audit from current snapshots and use the
original pin. Never refresh the fingerprint automatically. The fingerprint
detects changes. Authorization and review remain with the host. Discard
the audit and derived columns when the snapshot ends. Do not fall back
to plain discovery on failure.

- `inspect` exposes each candidate's named hops and flags. No path,
  an unknown field, stale binding, exhausted search or missing evidence
  leaves `selected` unset. Search allows 4,096 edge checks and eight
  hops. Even a shorter route needs approval on a tie.
- `Finding.check_hint` checks structured, directed AO key pairs. Consecutive
  components of one composite hop can appear in any order. A missing pair
  yields `PARTIAL_COMPOSITE`. Duplicate components, changed endpoints and a
  shorter route yield `ROUTE_MISMATCH`. Wrong key pairs yield `ROLE_MISMATCH`.
  Malformed components and method or trim transformations are unsupported.
  `KEYS_MATCH` describes only key identity.
- `report_column` requires a matching post-import projection, a PostgreSQL
  snapshot in the public schema and exact approved field and edge keys.
  A grouped join lost to a parallel sibling requires an explicit pin,
  one surviving known sibling, every physical and semantic pair and a
  validated, mandatory PostgreSQL FK covering the whole tuple. A semantic
  veto blocks it. A changed projection blocks every column.
- Use `role_sql.CompositeEdge("orders", "customers",
  (("tenant", "org"), ("buyer", "id")))` for a grouped PostgreSQL
  target key. All pairs share one alias. The verified compiler checks
  the complete primary key and types. For a composite PostgreSQL fact,
  give `Dataset.key` and `Sum.key` the same tuple of all key columns.
  Use simple ASCII identifiers with their original case, up to 63 bytes.
  SQLite requires single keys. No SQL from the source
  document is executed.

#### Run the approved report with current import checks

For a later request, the host can pass the original group pin and fresh,
authorized documents to the router. Use the same transaction and output
contract as above. Here the month is local to the fact and the host has
approved the value and requires that filter. The host supplies one ordered
sequence of AO hop dictionaries from a single suggested route per occurrence.
Never concatenate alternative suggestions or send a SQL string.

```python
from seocho.semantic_layer.ossie_import import ImportedColumn, ImportedReport

month = Reference("sales/filter/0", "orders", "orders", "fiscal_month")
request = ImportedReport(
    source=source, converted=converted, exported=exported,
    workspace_id=data.workspace_id, dataset_id=data.dataset_id,
    revision=data.catalog.version,
    fields=(ImportedColumn(group, pin, tuple(ao_hops)),),
    filters=((ImportedColumn(month), approved_month),),
    metric="revenue", unit="USD",
)
report = router.run(
    scope, db, data, expected, imported=request, required_filters=("fiscal_month",)
)
for check in report.hint_checks:
    print(check.occurrence, check.status, check.path)
```

The `imported_sql` route rebuilds one audit, resolves each occurrence separately
and runs the ordinary parameterized compiler with its grain and access checks.
Use up to eight fields and eight equality filters, with at least one reference.
A distinct occurrence ID is required even when grouping and filtering on the
same column. Without a pin both catalogs must resolve uniquely. Conflicting
hints require clarification. A partial composite can only use the complete
verified key. A valid host pin and matching metadata allow the approved path
to run despite a conflicting suggestion. No hint can override review flags,
stale approvals, missing foreign keys or a missing required filter.

The host must validate the requested metric, permitted filter values and
evidence before constructing this object. Treat a model choice as a proposal.
`Clarify` ends this attempt. Request clarification or a fresh review and
never forward the failed input to a memory writer. The route performs no
model call, memory write or result reuse. Existing routes return an empty
`hint_checks` tuple.

#### Reuse an approved report after import

For a single reviewed fact metric, keep a trusted registry entry per report.
This example assumes a reviewer approved both the grouping and filter
through the handoff below. Keep the approval key and report ID distinct.
The report catalog version is independent of an AO export generation.

```python
from seocho.semantic_layer.ossie_import import Reference
from seocho.semantic_layer.reviewed_import import ReviewedImport, Selection

entry = ReviewedImport(
    workspace_id=data.workspace_id, dataset_id=data.dataset_id,
    revision=data.catalog.version, key=approval_key,
    dimensions=(Selection(Reference("group/0", "orders", "countries", "id"),
                          ("customer", "buyer_country")),),
    where=(Selection(Reference("filter/0", "orders", "countries", "id"),
                     ("shipping",)), "CA"),
    metric="revenue", unit="USD",
    output=(("buyer_country", "TEXT"), ("revenue", "INTEGER")),
)
result = entry.run(router, scope, db, data, source=source,
                   converted=converted, exported=exported)
```

Resolve up to eight dimensions and one equality filter on a common
fact branch. After checking names, require a complete bounded search.
For reachable references, check explicit paths before ambiguity.
The following order applies across the supported metric references.

| First matching condition | Outcome |
|---|---|
| A dimension is unreachable | `E_NO_PATH` |
| Only the filter is unreachable | `E_UNSUPPORTED_FILTER_PATH` |
| A chosen route no longer reaches its destination | `E_INVALID_PATH_BINDING` and a one-based failed step |
| An unbound reference has multiple routes | `E_AMBIGUOUS_PATH` |

The invalid-binding error is proposed in [Ossie #1105](https://github.com/apache/ossie/issues/1105).
This implementation covers a subset. Stored reports also require an
explicit path for every remote reference, even if only one route exists.
Resolution produces temporary pins on this read. Existing whole-document
pins still expire on a source edit.

Recheck physical and semantic keys and the host catalog. Recompile the
reviewed plan and compare its binding and the entire requested plan.
A key edit with unchanged names can pass resolution and fail this check.
A description edit can pass if the catalog version and all dependencies
match. A successful read uses four receipt reads across preview and
confirmation and returns up to 100 current rows. It makes no model call
and writes no memory. A changed grant, old review or inconsistent export
must withhold the result. The host owns synchronization across systems.
See the [optional HTTP MCP tool](https://github.com/tteon/seocho/tree/main/examples/auto_ontology#offer-a-reviewed-report-by-id).

### Publish and reuse

Register the `sql_handoff.RULE` binding in an approved ontology.
Call `Handoff.propose`, sync the projection, then have an independent
reviewer call `approve` with a separately checked plan, output and
evidence reference. Sync again before sharing the opaque key. Keep
`Reviewed.to_json()` in a protected host store and restore its exact
string with `Reviewed.from_json()`. The example uses an in-process
mapping. The host provides persistence and retention. Protect filters,
identities, evidence, prompts, changes and results from logs.

The default freezes every filter. Both participants must provide the same
`allowed_edits` at proposal and approval, for example
`((Change("year", 2024, 2025),),)`. The reader may request one complete
ordered group using `changes=(Change("year", 2024, 2025),)`. Up to 32
alternatives of 1 to 8 changes are allowed. Combining groups needs its own
review. The fingerprint covers the alternatives. A value-only edit reuses
the statement compiled on this transaction and replaces its bound arguments.

Use a reviewed `Change("year", 2024, 2025)` to replace a filter or an explicit
`None` after value to remove it. The host must authorize any broadening.
Keep mandatory access constraints in the database. Adding a filter needs
a new plan. Each edit starts at the saved definition. The returned
`prior_receipt` covers that definition only. Check `applied_changes`,
`effective_plan` and the new rows separately. To retire a definition call `withdraw`
and sync. Never reuse a result after its authorization expires.

### Confirm a saved report before reuse

A saved report can group by the buyer's region even when the next request
asks about the seller. The totals could be identical. In an interactive host
use a preview to show the role for each field and filter, then require a
fresh selection. Keep the preview on the server. Do not infer approval from
the report key or a model reply.

```python
from seocho.semantic_layer.sql_router import Budget, Confirmed
from seocho.semantic_layer.verified_sql import Change, Plan

required = ("year",)
preview = router.preview(
    scope, db, data, expected, previous=key, required_filters=required,
    changes=(Change("year", 2024, 2025),),
)
# Display these pairs with the measure, unit, catalog version and review revision.
groups = tuple(zip(preview.plan.fields, preview.field_roles, strict=True))
filters = tuple(zip(preview.plan.filters, preview.filter_roles, strict=True))
```

For example, show **Revenue in USD, grouped by buyer region, year 2025,
buyer segment small**. A local field has an empty role path. Offer a way
to cancel or pick a different definition. Release the read transaction
while waiting. After a deliberate choice, reconstruct the request from
the user's selected controls. Use current access and a fresh snapshot.

```python
requested = Plan(
    "v1", ("region",), (("year", 2025), ("segment", "small")), "revenue", "USD"
)
result = router.run(
    scope, db, data, expected, required_filters=required,
    confirmed=Confirmed(preview, requested), budget=Budget(memory_reads=3),
)
```

The preview compiles with one receipt read and runs no report. The
`confirmed_sql` route checks the live review before compilation, again
after the grain guard just before dispatch, and after reading the result.
The three reads require an explicit budget. The existing `previous` route
continues to use two. Use a fresh `Usage` per operation. No model call is
needed. The consumer, dataset, role paths, effective plan, output, edits,
required filters and review must match. A changed binding or a lost grant
ends the attempt. Request a new selection after a change.

The review identifier covers the reviewed record and revision references.
It is for correlation within the trusted host. It confers no authority.
Keep the preview scoped to a single decision and discard it on completion,
expiry or cancellation. The host handles expiry and replay protection.
These are point-in-time checks. Revocation can race a check and a database
operation. Enforce access to the underlying rows in the database.

### Model and execution limits

The default budget disables models. To enable selection, pass a trusted
`Selector` and a positive `Budget` for calls, input and output tokens.
Supply only authorized, redacted questions and labels. Use the optional
`Menu.previous_question` field to distinguish a previous turn from the
current instruction. The adapter must account for the full chat template,
set a timeout, cap generation and turn retries off. Provider usage is
checked again on return. Inspect `choice_index` against the original
menu. A well-formed index can still express the wrong choice. Use a
fresh `Usage` object to inspect failed attempts. Ask for clarification
on ambiguity, invalid bindings, a stale receipt or an exceeded budget.

For named Chat Completions calls, supply `ToolSelector(count, complete)`
in place of the plain text adapter. Both callbacks receive the request
including the tool schema. The model chooses an index via `choose_report`.
Return the provider response with one completed call and positive integer
usage counts. The router rejects duplicate argument keys, extra fields,
invalid indices, multiple calls, truncation and missing usage. An abstention
of `-1` requests clarification. Missing or invalid counts stay unknown in
the meter. The model never supplies SQL or changes the plan.

#### Show a model suggestion without executing a report

When the host already knows the intended role, use the typed plan or
confirmed report directly. For an unresolved choice, show the authorized
options. Call `suggest` only if the user wants help interpreting them.
For example, the buyer and seller roles may have different output names.

```python
from seocho.semantic_layer.sql_router import Budget, Menu, Usage

menu = Menu(
    "Which region should I use?",
    (("Buyer's region", buyer_plan), ("Seller's region", seller_plan)),
)
meter = Usage()
hint = router.suggest(
    scope, db, data, menu, (buyer_output, seller_output),
    required_filters=("year",), usage=meter,
    budget=Budget(model_calls=1, input_tokens=4096, output_tokens=128),
)
```

The host supplies two to eight approved alternatives and one output contract
per option in order. The router compiles each option, checks permission and
sends only the redacted question, optional previous question and labels in
the selection prompt. The adapter must follow the accounting rules above.
The result contains `choice_index`, `label` and `usage`. Show it as an
unconfirmed suggestion alongside the original options. Never select a
default, infer consent from a suggestion or carry an index into another menu.

The call reads schema metadata. It does not execute a report, read a
saved review or publish a plan. A provider can still guess on an ambiguous
question. On `Clarify` ask for a decision without retrying. On access loss
discard the menu. After a decision validate the selected role, current
bindings, required filters and permissions again on a fresh snapshot.
`run(menu=...)` retains its original behavior of executing the model's
choice and is unsuitable for this confirmation flow.

Interactive hosts can opt into `tool_routing.next_action` separately.
Pass the remaining call and turn budgets including this step. Derive
availability from the tools offered now, the wallet and submission rules.
The helper may suggest asking, reserving a submission, letting the model
choose or stopping. Validate the returned call and its arguments in the
host. The helper does not run tools or establish that an answer is correct.

SQLite requires a transaction with `query_only` enabled on `main`.
PostgreSQL requires a read-only repeatable-read or serializable
transaction on `public`. Supply a trusted search path, statement timeout,
scoped privileges and a new snapshot for fresh data. Use one primary key
per table and explicit paths of up to eight edges. Select up to eight
fields, eight equality filters and an optional integer sum. The compiler
supports integer and text plus PostgreSQL fixed-width character and UUID
keys. Preserve native padding. Null output values, non-integral measures
and oversize results stop execution. An empty grouped result stays empty.
The row limit defaults to 100 and can be raised to 1,000. Validation can
scan the fact table. SQLite text primary keys also incur a duplicate check
under the join column's collation, which can differ from the index's.
The verified compiler rejects partial composite keys and unsupported
component types. To check this on a disposable database, try a dimension with
`PRIMARY KEY (id, region)` where `region` is an enum. Joining one order
worth 100 by `id` to two matching versions would count 200. The compiler
must reject this target before execution. A row cap does not bound intermediate work or bytes.

The host owns catalog versioning, evidence currency and DB identity.

A reader can still get a different group after a database migration.
In the [SQLite example](../examples/agent_memory/report_schema.py), both
`origin` and `destination` lead to `sites`. Ask which role to use before
approval. The router checks that the approved origin still uses the same
join key. But even with that key intact, changing `sites.segment` to
`COLLATE NOCASE` lets `SMALL` match the approved filter `small`.

Run `uv run python examples/agent_memory/report_schema.py`. At approval the
host privately pairs the review key with a digest of the two table definitions.
It checks the demo reader's access before reading the schema and compares
the digest in the same transaction as report execution. A row refresh
or an unrelated table can pass. A changed definition requires a fresh review.
This conservative example covers two known tables with SQLite's built-in
comparisons. It can flag harmless DDL and cannot detect a replacement
collation implementation under the same name. Keep enforcing database
identity and access separately.

Record the data snapshot separately if a result needs an audit trail.
The receipt checks bracket the read. They cannot atomically lock external
permissions, the graph and the data source together. See
[ADR-0245](decisions/ADR-0245-verified-sql.md).

## Hold an unverified SQL draft while clarifying a role

Interactive hosts may use `seocho.semantic_layer.interactive_sql` when
a tool refuses a submission or a role is unresolved. This helper has
no database or provider connection. The trusted host owns admission,
current authorization, validation, budget accounting and cancellation.

```python
from seocho.semantic_layer.interactive_sql import PendingSQL, Turn

turn = Turn(scope, request_id, "first", "sales", catalog_version, policy_version)
pending = PendingSQL(turn, ("customer-role",))
pending.hold(turn, draft)
action = pending.action(
    turn, turns_left=2, tools_left=2, can_ask=False, can_submit=True
)
assert action == "stop"
```

Use one serialized owner for each slot. Construct the turn from current
authenticated state on every operation. Pass opaque references for the
session, versions and evidence. The host identifies unresolved issues
before holding a draft. An empty set means the host has no outstanding
questions. If new issues appear, start a new slot. A fallback answer,
an unavailable question tool or an exhausted wallet never resolves an
issue. Record a confirmation only after the host verifies the answer
against that specific issue.

```python
pending.confirm(
    turn, "customer-role", evidence_ref=verified_ref, preserves_draft=True
)
refs = pending.resolutions(turn)
candidate = pending.take_for_validation(
    turn, turns_left=1, tools_left=1, can_submit=True
)
```

A correction requires `preserves_draft=False`. It discards the draft.
A successful take consumes it once. Treat the candidate as untrusted
and apply the host's normal SQL safeguards. Never pass it to the reviewed
report store or execute it on the strength of a confirmation. Close the
slot on cancellation, expiry or phase change. Avoid logging or persisting
the slot, its evidence references and its contents.

### Execute the reviewed choice once

When a reviewed report answers the question, the host can discard the draft
and use `seocho.semantic_layer.reviewed_turn`. The [runnable shop example](../examples/verified_report.py)
shows separate author, reviewer and reader roles.

1. Use `Router.preview` on an authorized read snapshot. Show the effective
   fields, filter roles, values, units and edits to the reader. Keep this
   exact preview and the original nonempty issue list private to the host.
2. Verify the reader's decision for **each** issue. Only then use
   `pending.confirm(turn, issue, evidence_ref=confirmation_ref(turn, issue, view), preserves_draft=False)`.
   The digest identifies the choice. It cannot authenticate a user or interpret
   an answer. A non-answer leaves the issue open. If the choice changes,
   restart with a fresh slot.
3. Call `run_reviewed_turn` with the authenticated turn,
   `Confirmed(view, requested)` from the independent request contract,
   expected output, required filters and live tool budgets. Use a current
   read-only transaction. A valid dispatch consumes the slot before policy
   and receipt checks, including on failure. Close unused slots explicitly.
   The router recompiles against the current catalog and reads fresh rows.

Allow one receipt check for preview and three for execution. The returned
report measures only execution. No model call or stored SQL draft is needed.
Keep one serialized owner per turn. The helper has no distributed replay
protection and supplies no fallback after a denial.

Hosts with an optional wait before the first submission can call
`submission_window(turns_left=..., tools_left=..., can_submit=..., blocked=..., needs_clarification=...)`.
Include the current decision in both budgets. `continue` leaves the host
policy in charge. On the last opportunity `offer_submit` permits the host
to drop just its optional delay. A blocked reply, outstanding question,
unavailable tool or exhausted budget returns `stop` at that boundary.
The host still checks the tool arguments, permitted SQL and result.
This helper never confirms an answer or submits one.

For a host that returns actionable validation errors, pass
`reserve_repair=True` to `submission_window`, `PendingSQL.action` or
`next_action`. With two opportunities left and all gates open, the host
can request submission now and keep the final call for a correction.
A successful submission ends the phase. Recheck budgets and permissions
before a retry. An unanswered clarification stays unresolved, even if
the simulator replied. Earlier offers can displace useful retrieval.
The option defaults to false.

For additional context, use `select_evidence(ranked, visible)` with up to
six distinct visible IDs. Supply a scoped `dependencies` reader only for
questions that need linked definitions. At most three lexical anchors
are expanded, inspecting at most five children each. Skip hidden IDs,
preserve anchor order and fill remaining slots from the ranking. With a
limit above three, links may fill spare slots even if only one lexical
match was found. An absent reader or a limit of three or less skips
graph access. The host
must bound bytes, tokens and reader cost separately. A linked candidate
can displace a useful lexical match. It never confirms a role.

These controls extend [ADR-0245](decisions/ADR-0245-verified-sql.md).
They leave existing loops unchanged. Run
`uv run pytest -q tests/seocho/test_interactive_sql.py` for the offline
state transitions and retrieval controls.

### One optional SQL schema retry

Use `seocho.semantic_layer.schema_retry.schema_retry` only after the host
classifies a failed SQL preflight. Pass the full authorized ranking for
one workspace, principal, database and catalog revision. Use unambiguous
IDs. The first `shown` entries must match the delivered prefix and the
first `hits` must be genuine text matches. Discard the ranking on change.

The selective policy retries a missing table with the next lexical results.
For a missing column it considers direct links if at least half the
tables and two of the first four delivered tables have neighbors. A
candidate needs links to two distinct seeds or one link and a text match.
Ties preserve ranking order. The policy keeps all prior tables and adds
up to six. The returned route is lexical when the selected set is unchanged.
Use the lexical and graph policies for controlled comparisons.

Pass a counter for the **entire** rendered retry prompt, including tools.
Supply the remaining input budget after the first call. A stop returns
no tables. The host must also enforce turn and output limits, record the
attempt before dispatch, and check actual usage. Keep clarification and
policy checks in force. A missing role, a user non-answer and a failed
permission check are never schema errors. A ranked link grants no
authority to run a query or store an approved role. Omit this helper to
keep the original behavior. See `tests/seocho/test_schema_retry.py`.

### Request-local Cypher memo

Only the connector's successful row arrays enter the graph tool memo.
Reuse requires the same target, database, principal, workspace, ontology
context and exact query text. The cache also accepts JSON parameters with
typed scalar identity. A failed read can be retried within the request.
Never share this memo between requests or use a hit as approval of a fact.

### Scoped local graph reads

Set a nonempty workspace on the SDK client. Generated reads require that workspace
on each node and relationship, including intermediate hops. Rows marked with
`_superseded_by` are excluded. For old imports, verify ownership and reindex
untagged edges before switching. A missing tag can now yield fewer results.

The planner requires a matching declared schema for specialist metrics.
Preserve unit, currency and period alongside the value in result adapters.
Deterministic comparisons report conflicting evidence and leave unitless
numbers unmarked. They do not convert exchange rates or reconcile calendars.

### Repeated embedding scores

With the matching optional seocho-core wheel, the first eligible call scores
directly. On a repeat of the same ordered nonempty labels, the scorer builds
a Rust matrix. Later calls reuse it. This retains one snapshot per scorer.
Its vectors and norms together are capped at 8 MiB. Python keys, temporary
conversion buffers, overlapping calls and the original text cache cost extra.
Below 64 rows or above the cap the one-shot scorer stays active. The threshold
is a conservative policy, not a measured optimum. Older wheels still work.

Run `PYTHONPATH=src python scripts/benchmarks/embedding_matrix.py > scores.csv`
with a release wheel installed. On one Ubuntu host, 2,048 synthetic rows of
384 floats, four warm-ups, 31 shuffled rounds and two alternating queries gave
these milliseconds per call. Embeddings were already available.

| Operation | Median | p95 |
| --- | ---: | ---: |
| Previous native batch | 6.50 | 6.76 |
| First eligible call | 6.57 | 6.73 |
| Build on second call | 7.61 | 7.88 |
| Reuse | 1.39 | 1.43 |
| Rotate candidate order every call | 6.61 | 6.71 |

All scores matched the Python reference after rounding to four places.
In this fixture the first two calls together cost more. The third recovered
that cost. Reordering showed no gain. These timings exclude embedding
inference, model quality, graph access and application startup.
