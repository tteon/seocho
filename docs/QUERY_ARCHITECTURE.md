# Query Architecture

This page explains how SEOCHO turns a question into graph-grounded evidence and
a supported answer. Read `docs/ARCHITECTURE.md` first if you only need the
system overview.

## Query In One Page

The query plane owns four decisions:

| Decision | Question | Main owner |
|---|---|---|
| intent | what does the user need answered? | `src/seocho/query/intent.py` |
| retrieval | which graph facts are relevant and answerable? | `src/seocho/query/` |
| execution | which query path is allowed and safe? | `src/seocho/query/cypher_validator.py` |
| answer | what can be said with the evidence? | semantic answer contracts |

The query layer should produce evidence, not just a fluent answer.

## Text2Cypher in the local SDK

`Seocho.local(...).ask()` defaults to `engine="deterministic"`. The
planner uses a model to extract intent and a Cypher builder to assemble a
query. The name describes the builder. Model calls can still occur.

Choose `engine="structured"` for the local schema-guided generator. In
the [Quickstart](../QUICKSTART.md) SDK example, run this inside the
`try` block after adding the note.

```python
result = client.ask_response(
    "Who is the CEO of Acme Corp?", database="neo4j", engine="structured"
)
metadata = client.last_query_metadata
trace = metadata.get("structured") or {}
print(result.response)
print(metadata.get("answer_source"), trace.get("schema_source"))
print(trace.get("repair_attempts"), trace.get("row_count"))
print(metadata.get("cypher"))
```

Use a dedicated client for this sequential diagnostic. The last query
can change between requests on a shared client. Review generated query
text locally before including it in any log. The HTTP client has separate
chat and semantic routes. It does not forward this local engine selector.
With `SEOCHO_SEMANTIC_LAYER=1` and a configured observation vocabulary,
the local SDK can answer an exact metric lookup or ask for a period first.
See [Observation manifests](#observation-manifests) for setup.

A possible read for the sample relationship is shown below. The binding
for `$company` is `Acme Corp`. The runtime supplies the workspace and row cap.

```cypher
MATCH (p:Person {_workspace_id: $workspace_id})-[:CEO_OF]->
      (c:Company {_workspace_id: $workspace_id, name: $company})
RETURN p.name AS ceo
LIMIT $limit
```

1. `StructuredQueryOrchestrator` uses a pinned schema and policy when a
   matching snapshot is available. Otherwise it reads graph labels and
   relationship types and derives policy from the active ontology.
2. `generate_grounded_cypher` requests a read query and value parameters.
   The runtime controls `workspace_id` and `limit`. Name resolution
   applies to recognized entity-name bindings. Business filters such as
   currencies and statuses retain their values.
3. `validate_text2cypher_fallback` checks the generated query against its
   policy. The local structured engine allows one retry with violation
   feedback by default. Its budget is separate from the public
   `repair_budget` argument for the default pipeline. This retry handles a
   validation rejection, not arbitrary database exceptions.
4. The governed store checks workspace binding before execution. A valid
   query can still select the wrong relationship or direction. Check the
   evidence against the source.

Branch on `answer_source` instead of parsing the English text. For example,
a zero count is a result row. An empty read alone cannot establish that a
relationship does not exist.

| Local `answer_source` | What occurred | Next check |
|---|---|---|
| `structured_guardrail_rejected` | Validation exhausted its retries. No generated read or answer synthesis ran. | Inspect the declared identifiers and scope. |
| `structured_no_evidence` | The read returned no rows. Synthesis was skipped. | Check the source, filters and direction. |
| `structured` | The read returned rows, possibly an aggregate of zero. | Verify the result and its support before reuse. |

See [engine selection](https://github.com/tteon/seocho/blob/main/docs/decisions/ADR-0205-structured-engine-axis.md),
[grounded generation](https://github.com/tteon/seocho/blob/main/docs/decisions/ADR-0208-grounded-text2cypher.md) and
[repair](https://github.com/tteon/seocho/blob/main/docs/decisions/ADR-0209-text2cypher-repair-loop.md).

## Answer preferences

The default local engine passes [`query_context`](https://github.com/tteon/seocho/blob/main/docs/SDK_CONTRACT.md#query-context-for-local-answers)
to the model only in the final user message of an existing `answer_synthesis`
call. The planner, Cypher builder, graph reads, repair and fallback
decisions use the original question. A reader's role cannot select a
manifest, grant access or fill a missing fact.

Exact observations, clarifications and computed answers return directly.
If observation lookup falls through to the normal pipeline, the usual
synthesis rules apply. The SDK skips preferences when a terse output
directive is active, the drift policy marks the result as blocked, or
neither graph values nor vector or chunk text provide any content.
See [ADR-0224](https://github.com/tteon/seocho/blob/main/docs/decisions/ADR-0224-query-context-synthesis-only.md).

## End-To-End Data Flow

```text
external data
  -> ontology-shaped extraction
  -> entity linking and deduplication
  -> rule assessment
  -> graph write with provenance
  -> user question
  -> query intent
  -> graph evidence
  -> supported answer
```

Query behavior depends on the same ontology context used during indexing. If
the query loses that context, the answer can become fluent but no longer
auditable.

## Query-Time Semantic Flow

The default semantic path is built for hard entity disambiguation:

```text
user question
  -> semantic layer
     - extract candidate entities
     - search graph fulltext index
     - apply contains-based fallback
     - use ontology labels and aliases when available
     - deduplicate candidates
  -> route to LPG, RDF, or hybrid path
  -> answer generation
  -> support assessment
```

This path exists because user wording rarely matches graph labels exactly.
Fulltext-first lookup improves recall, while semantic deduplication reduces
wrong-node selection before Cypher execution.

## Canonical Ownership

| Layer | Owns | Main files |
|---|---|---|
| query engine | planning, execution, answer shaping | `src/seocho/query/*` |
| phase A | intent, support, strategy, Cypher validation | `intent.py`, `strategy_chooser.py`, validators |
| phase B | constraint slices and run metadata | `constraints.py`, `run_registry.py` |
| phase C | entity resolution, routing, LPG/RDF specialists | `semantic_agents.py` |
| phase D | shared semantic orchestration | `semantic_flow.py` |
| compatibility | runtime injection and legacy aliases | `extraction/*` |

Rule of thumb: add new query behavior under `src/seocho/query/`. Keep
`extraction/*` focused on compatibility, transport, and runtime injection.

## Execution Modes

### Semantic Graph QA

```text
user -> semantic layer -> route -> LPG/RDF specialist -> answer generator
```

Use this as the default path for graph-grounded questions. It is the clearest
path for ontology-aware retrieval, candidate review, and evidence tracking.

### Parallel Debate

```text
user -> debate orchestrator -> graph-specific agents -> shared memory -> synthesis
```

Use this for explicit multi-graph or multi-database comparison. It is not the
first-run default. Runtime payloads should report readiness and degraded state
when some graph agents are skipped.

### Legacy Router

```text
user -> router -> specialist -> supervisor -> answer
```

This path exists for compatibility. New graph QA behavior should move through
the semantic query path unless a compatibility test requires otherwise.

## Graph CoT Lane

`query_mode="graph_cot"` keeps the public semantic API surface, but its internal
lane is more explicit:

```text
user question
  -> semantic layer
  -> query supervisor
  -> text-to-cypher agent
  -> answer generation agent
  -> answer guardrail agent
  -> final response
```

Typed artifacts live in `src/seocho/query/graph_cot_contracts.py`. Per-agent
reasoning and tool specs live in `src/seocho/query/graph_cot_design.py`.

## Intent-First Graph-RAG Contract

Semantic QA should move toward an explicit intent-to-evidence contract:

| Field | Purpose |
|---|---|
| `intent_id` | stable name for the answer task |
| `required_relations` | graph relations needed to answer |
| `required_entity_types` | entity types that must be resolved |
| `focus_slots` | values the answer must fill |
| `selected_triples` | evidence selected from graph context |
| `slot_fills` | values found in evidence |
| `missing_slots` | answer gaps that remain |
| provenance and confidence | why the answer can be trusted |

This keeps retrieval accountable to answerability instead of vague local
similarity.

See `docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md` for the full handoff contract.

## Cypher Safety

Cypher generation and templates must stay validation-first:

- validate identifiers before execution
- prefer `elementId()` over deprecated internal ID assumptions
- distinguish empty result from connector failure
- return insufficient evidence when required slots are missing
- preserve graph/database/workspace scope in trace metadata

Do not treat a syntactically valid query as proof that the answer is supported.

## Entity And Vocabulary Layer

The vocabulary layer reduces brittle keyword matching. It turns labels, aliases,
and rule-derived terms into a governed lookup surface.

| Plane | Responsibility |
|---|---|
| control plane | lifecycle, promotion gates, workspace overrides |
| data plane | term generation, enrichment, provenance |
| runtime | lightweight query-time term expansion |
| offline governance | heavier ontology reasoning and OWL inspection |

Offline ontology governance should stay out of request-time code.

## Evidence Standard

A supported answer should make these reviewable:

| Evidence | Why it matters |
|---|---|
| ontology context hash | proves the query used the same contract as indexed data |
| selected graph entities | shows what the query grounded on |
| selected relationships or triples | shows answer support |
| missing slots | prevents false completeness |
| trace metadata | explains routing and tool calls |
| run metadata | makes later debugging possible |

Performance or production claims require live runs against named services and
recorded environment details. Mocks are useful for contract tests, not for
scalability claims.


## Observation manifests

Suppose a library tracks how many books each branch lent per year.
For a **local** client, set `SEOCHO_SEMANTIC_LAYER=1` and pass a manifest
for the branch identifiers and metric names in your graph.

```python
from seocho import Seocho
from seocho.query.arbiter import OntologyManifest
from seocho.semantic_layer import ConceptRegistry, ExactEntityResolver, MetricConcept

library = OntologyManifest(
    "library",
    ConceptRegistry((MetricConcept("loans", "Loans", ("books lent",), "count"),)),
    ExactEntityResolver({"North": "site:001"}),
)
client = Seocho(
    ontology=ontology, graph_store=store, llm=llm, workspace_id="w",
    observation_manifests=[library],
)
try:
    print(client.ask("How many loans did North record in 2024?"))
finally:
    client.close()
```

This example assumes an existing local ontology, store and model. Load
the facts in advance. The domain reader expects this graph layout.

| Record | Required properties for the example |
|---|---|
| `e:Entity` | `entity_key="site:001"` |
| `(e)-[r:HAS_OBSERVATION]->(o)` | the stated direction |
| `o:Observation` | `concept_id="loans"`, `period_key="calendar:2024:FY"`, `value_num=123`, `unit="loans"` |

Set `_workspace_id="w"` and `ontology_id="library"` on **all three**
records. A nonempty `_superseded_by` excludes that record. The expected
answer for these slots is `123 loans (calendar:2024:FY)`. Entity aliases
are case sensitive. Metric aliases ignore case and repeated whitespace.
Unqualified years and quarters use calendar time. Supply `FY2024` or
`fiscal Q3 2024` for fiscal time.

The model extracts slots. A single resolved observation supplies the
number and unit. Tied manifests, ambiguous aliases, duplicate rows and
aggregation requests yield no structured answer. The SDK can still run its
normal retrieval pipeline on fallback. Check `client.last_query_metadata`
for `answer_source="observation"`. Missing periods can prompt clarification.
GraphCoT and database-specific ontology overrides bypass this optional lane.

**Migration.** Enabling the flag alone no longer loads the finance vocabulary.
Use `ontology_profile="finance"` or `"fibo"` with the flag for the built-in
CIK reader and dual writer. Explicit manifests take precedence on reads.
The reserved manifest ID `finance` selects the legacy Company and CIK layout.
Direct callers of `semantic_answer` should pass manifests or supply both
`registry=default_registry()` and `resolver=default_resolver()` for that layout.
The custom manifest reader does not create or migrate records.
