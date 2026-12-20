# Apply Your Data to SEOCHO

SEOCHO is easiest to adopt when you treat it as a runtime with a clear order of
operations:

1. put your data into a graph target
2. query through the semantic layer first
3. enable bounded repair for hard questions
4. use advanced debate only when you explicitly need cross-graph comparison

This document is the shortest path from "I have data" to "I can query it
through the SDK and API."

This page is the bring-your-own-data path. It is not the benchmark contract;
use `BENCHMARKS.md` for private corpus evaluation rules.

Before you start, know the main local locations:

- ontology file: usually `schema.jsonld`
- local graph data: `data/neo4j/`
- semantic artifacts: `outputs/semantic_artifacts/`
- rule profile registry: `outputs/rule_profiles/rule_profiles.db`

See `FILES_AND_ARTIFACTS.md` if you want the full map and inspection commands.

## Path Summary

| Step | Decision | Default recommendation |
|---|---|---|
| ingest | choose `add(...)`, `raw_ingest(...)`, or `add_graph(...)` | use `raw_ingest(...)` for repeatable datasets |
| target | choose a graph/database boundary | one dataset -> one `target_database` |
| query | choose the query surface | start with `ask(...)`, then use `semantic(...)` for debugging |
| repair | decide whether to retry constrained graph queries | use `reasoning_mode=True` with `repair_budget=1..2` |
| advanced comparison | decide whether debate is needed | reserve `advanced(...)` for explicit graph comparison |

## 1. Pick an Ingestion Path

Start by choosing the smallest path that matches your data.

| Method | Use it when | Output to inspect |
|---|---|---|
| `add(...)` | one short note or memory-style developer path | `memory_id` |
| `raw_ingest(...)` | records, batches, files, or ETL output | status and processed count |
| `add_graph(...)` | you already have ontology-shaped nodes and relationships | graph summary and validation metadata |
| qualification store | you need reviewable deduplication or canonical projection | curation cases and projection stats |

Most teams should start with `raw_ingest(...)`. Use the other paths only when
your input shape already makes them a better fit.

### 1.1 One Short Note

Use `add(...)` when you have one small piece of text and want the memory-style
developer path.

```python
from seocho import Seocho

client = Seocho(base_url="http://localhost:8001", workspace_id="default")

memory = client.add(
    "Alex manages the Seoul retail account.",
    metadata={"source": "crm_note"},
)

print(memory.memory_id)
```

### 1.2 Records, Files, Or ETL Output

Use `raw_ingest(...)` when you already have records, batches, files, or ETL
output and want a repeatable dataset load.

```python
result = client.raw_ingest(
    [
        {"id": "acct-1", "content": "ACME acquired Beta in 2024."},
        {"id": "acct-2", "content": "Beta provides risk analytics to ACME."},
    ],
    target_database="accounts_graph",
)

print(result.status)
print(result.records_processed)
```

### 1.3 Already-Shaped Graph Payloads

Use `add_graph(...)` when you are working in the local SDK, already have
ontology-shaped `nodes` / `relationships`, and want SEOCHO to keep SHACL
validation, provenance shaping, and layered `Document -> DocumentVersion ->
Section -> Chunk` materialization without re-running text extraction.

```python
memory = client.add_graph(
    {
        "nodes": [
            {"id": "acme", "label": "Company", "properties": {"name": "ACME"}},
        ],
        "relationships": [],
    },
    content="# Overview\n\nACME entered Asia.\n\n## Risks\n\nACME faces supply chain pressure.",
)

print(memory.memory_id)
print(memory.metadata["layered_graph_summary"]["section_count"])
```

### 1.4 Reviewable Entity Curation

When you also want a curation workflow for duplicate entities, configure a
local qualification store up front. SEOCHO records the observed graph there
before cross-chunk dedup, then lets you review and project canonical entities
separately from the raw ingest graph.

```python
from seocho import Seocho

client = Seocho(
    ontology=ontology,
    graph_store=graph_store,
    llm=llm,
    qualification_store_path=".seocho/qualification.db",
)

memory = client.add_graph(graph_payload, content=raw_text)
run = client.qualify_graph(database="contractslpg", modes=("text", "graph"))
case = client.list_curation_cases(run_id=run.run_id)[0]
client.apply_curation_decision(case.case_id, action="merge")
projection = client.project_canonical_graph(database="contractslpg", run_id=run.run_id)

print(projection.nodes_written)
```

SQLite is the default curation backend because qualification is mostly mutable
case/decision work. If you want larger offline analytical scans, install the
optional DuckDB extra and pass `qualification_store_backend="duckdb"`.

### 1.5 External Tools And Connectors

Use `seocho connect` when your data already lives in Notion, Slack, DataHub,
PostgreSQL, Neo4j/DozerDB, LangChain loaders, or LlamaIndex loaders. The
connector layer is a materialization step: it reads the external system,
writes a normalized JSONL file, and leaves ontology extraction and graph
shaping to the normal SEOCHO run.

```bash
seocho connect notion --data-source-id "$NOTION_DATA_SOURCE_ID" \
  --output .seocho/connectors/notion.jsonl

seocho connect slack --channel "$SLACK_CHANNEL_ID" \
  --output .seocho/connectors/slack.jsonl

seocho connect datahub --server "$DATAHUB_SERVER" \
  --query "*" \
  --output .seocho/connectors/datahub.jsonl

seocho connect postgres --dsn-env DATABASE_URL \
  --schema public \
  --output .seocho/connectors/postgres.jsonl

seocho connect neo4j --database neo4j \
  --output .seocho/connectors/neo4j.jsonl
```

Then point a run spec at the generated file:

```yaml
ontology: ./schema.yaml
documents:
  path: ./.seocho/connectors/notion.jsonl
questions:
  - What decisions and risks should we review?
```

Connector JSONL preserves provider metadata and redacts obvious secret-like
keys before writing. Keep tokens in env vars, not in run specs or committed
files. See [Connectors](https://github.com/tteon/seocho/blob/main/docs/CONNECTORS.md)
for provider notes and the Python LangChain/LlamaIndex converters.

## 2. Structure Records for Raw Ingest

The minimum useful record is:

```json
{
  "id": "record-1",
  "content": "ACME acquired Beta in 2024."
}
```

Recommended additions:

- `metadata.source`
- `metadata.document_type`
- `metadata.timestamp`
- stable IDs from your existing system

Example:

```python
records = [
    {
        "id": "ticket-1024",
        "content": "Customer reports recurring API timeout on Seoul retail sync.",
        "metadata": {
            "source": "support",
            "priority": "high",
            "customer": "ACME",
        },
    },
]
```

## 3. Choose a Target Graph

`target_database` is the physical ingest target.

Use a separate target when:

- the dataset has its own schema or ontology assumptions
- you want clean evaluation boundaries
- you expect to compare multiple graphs later

Start simple:

- one dataset -> one `target_database`
- query that same target through `graph_ids` or `databases`

Inspect available graph targets:

```python
for graph in client.graphs():
    print(graph.graph_id, graph.database, graph.ontology_id, graph.vocabulary_profile)
```

## 4. Query in the Right Order

### 4.1 Start with `ask(...)` or `chat(...)`

```python
print(client.ask("What do you know about Alex?"))
```

### 4.2 Use `semantic(...)` for graph-grounded retrieval

```python
semantic = client.semantic(
    "Who manages the Seoul retail account?",
    graph_ids=["kgnormal"],
)

print(semantic.route)
print(semantic.response)
```

### 4.3 Turn on bounded repair for harder questions

```python
semantic = client.semantic(
    "What is Neo4j related to GraphRAG?",
    graph_ids=["kgnormal"],
    reasoning_mode=True,
    repair_budget=2,
)

print(semantic.semantic_context["reasoning"])
```

### 4.4 Use `advanced(...)` only for explicit graph comparison

The default registry exposes one graph. For this example, replace
`catalog` and `support` with two graph IDs available to your account.
Check `client.graphs()` first.

```python
advanced = client.advanced(
    "Compare what the catalog and support graphs know about ACME.",
    graph_ids=["catalog", "support"],
)

print(advanced.debate_state)
print(advanced.response)
```

## 5. Use the Builder Surface When You Want One Explicit Plan

```python
result = (
    client.plan("Who manages the Seoul retail account?")
    .on_graph("kgnormal")
    .with_repair_budget(2)
    .run()
)

print(result.route)
print(result.response)
```

## 6. API Example

```bash
curl -sS -X POST http://localhost:8001/platform/ingest/raw \
  -H "Content-Type: application/json" \
  -d '{
    "workspace_id": "default",
    "target_database": "accounts_graph",
    "records": [
      {"id": "acct-1", "content": "ACME acquired Beta in 2024."},
      {"id": "acct-2", "content": "Beta provides risk analytics to ACME."}
    ]
  }' | jq .
```

```bash
curl -sS -X POST http://localhost:8001/run_agent_semantic \
  -H "Content-Type: application/json" \
  -d '{
    "workspace_id": "default",
    "query": "What is ACME related to?",
    "databases": ["accounts_graph"],
    "reasoning_mode": true,
    "repair_budget": 2
  }' | jq '{route, response, reasoning: .semantic_context.reasoning}'
```

## 7. Where Ontology, JSON-LD, and SHACL Fit

You do not need to start by hand-authoring every ontology artifact.

If you already have a local ontology, do not duplicate it manually for runtime
semantic artifacts. Promote the same ontology into the runtime contract:

```python
from seocho import Ontology, Seocho

ontology = Ontology.from_jsonld("schema.jsonld")
client = Seocho(ontology=ontology)

artifacts = client.approved_artifacts_from_ontology()
draft = client.artifact_draft_from_ontology(name="finance_core_v1")
```

The practical order is:

1. ingest representative data
2. inspect graph targets and semantic behavior
3. add approved semantic artifacts when you need stronger constraints,
   repeatability, or more deterministic retrieval

Those artifacts matter most when:

- text-to-cypher needs tighter relation/property constraints
- you want stable query behavior across runs
- you need governance around approved ontology/shape changes

## 8. Recommended Adoption Pattern

For most teams, this is the right progression:

1. `raw_ingest(...)` a small but representative dataset
2. validate with `ask(...)` and `chat(...)`
3. switch important questions to `semantic(...)`
4. enable `reasoning_mode=True` for difficult graph questions
5. reserve `advanced(...)` for explicit comparison or disagreement analysis

## 9. Read Next

- `PYTHON_INTERFACE_QUICKSTART.md`
- `../QUICKSTART.md`
- `GRAPH_MEMORY_API.md`
- `GRAPH_RAG_AGENT_HANDOFF_SPEC.md`
