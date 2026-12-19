---
title: SDK Overview
description: Ontology-first Python SDK for knowledge graph construction and querying
---

# Python SDK

Define your ontology once, then use the same contract for indexing, query
planning, validation, and runtime semantic artifacts.

SEOCHO is strongest when you need more than generic memory:

- ontology-first extraction and querying
- Neo4j or DozerDB as the graph-native runtime
- governed JSON-LD, SHACL, constraints, and runtime artifacts
- local SDK authoring with HTTP runtime consumption

## Install

For a first run without a graph server or key, try the [offline demo](/docs/quickstart/).

The live examples use a dedicated Neo4j or DozerDB server. Set `NEO4J_URI`
(for example, `bolt://localhost:7687`), `NEO4J_USER`, `NEO4J_PASSWORD` and `MARA_API_KEY` in your
environment. Indexing writes data and model calls can incur charges.

From [SEOCHO main](https://github.com/tteon/seocho) in a POSIX shell, run

```bash
uv sync --locked --python 3.12 --extra local
source .venv/bin/activate
```

An application that only talks to a running SEOCHO service can use
`uv pip install seocho` and `Seocho(base_url=...)` instead.

## Quick Example

```python
import os
from seocho import Seocho, Ontology, NodeDef, RelDef, Property

ontology = Ontology(
    name="work",
    nodes={
        "Person": NodeDef(properties={"name": Property(str, unique=True)}),
        "Company": NodeDef(properties={"name": Property(str, unique=True)}),
    },
    relationships={
        "WORKS_AT": RelDef(source="Person", target="Company"),
    },
)

client = Seocho.local(
    ontology,
    graph=os.environ["NEO4J_URI"],
    neo4j_user=os.environ["NEO4J_USER"],
    neo4j_password=os.environ["NEO4J_PASSWORD"],
)
try:
    client.add("Marie Curie worked at the University of Paris.", database="neo4j")
    print(client.ask("Where did Marie Curie work?", database="neo4j"))
finally:
    client.close()
```

If you want the product rationale first, read [/docs/why_seocho/](/docs/why_seocho/).

## What the Ontology Controls

| Stage | What happens |
|-------|-------------|
| **Extraction** | Ontology tells the LLM what entity types and relationships to look for |
| **Querying** | Ontology gives the LLM full schema context for Cypher generation |
| **Validation** | SHACL shapes are derived → catches type errors and cardinality violations |
| **Constraints** | `UNIQUE`/`INDEX` statements generated and applied to Neo4j |
| **Denormalization** | Cardinality rules determine what's safe to flatten |

## Key Features

| Feature | What it does |
|---------|-------------|
| `s.index_directory("./data/")` | Index .txt, .md, .csv, .json, .jsonl, .pdf files |
| `s.ask("question", reasoning_mode=True)` | Auto-retry with relaxed queries if first attempt fails |
| `s.session("name")` | Agent session with context persistence across operations |
| `AgentConfig(execution_mode="agent")` | LLM agent with tool use (extract/validate/score/write) |
| `AgentConfig(execution_mode="supervisor", handoff=True)` | Sub-agent hand-off between IndexingAgent and QueryAgent |
| `RoutingPolicy(latency=0.1, information_quality=0.8)` | 3-axis trade-off for routing decisions |
| `onto_a.merge(onto_b)` | Combine two ontologies with conflict resolution |
| `onto.migration_plan(new_onto)` | Schema evolution with generated Cypher statements |
| `s.migrate("db", new_onto)` | Execute migration plan against live database |
| `s.promote_artifact(artifact, "db")` | Promote approved artifact to production ontology |
| `s.coverage_stats("db")` | Per-label node/rel population counts vs ontology |
| `s.register_ontology("db", onto)` | Different schema per database |
| `ontology.to_jsonld("schema.jsonld")` | Version-controlled schema files |
| `Workbench` | Compare ontology/model/prompt combinations at scale |
| `enable_tracing(backend="console")` | Pluggable observability (console, JSONL, OTLP) |

## Agent Sessions

```python
with s.session("analysis") as sess:
    sess.add("Samsung CEO Jay Y. Lee reported $234B revenue.")
    sess.add("Apple CEO Tim Cook reported $383B revenue.")
    answer = sess.ask("Compare Samsung and Apple revenue")
    # Structured entity context passed to QueryAgent
```

Three execution modes: `pipeline` (default, deterministic), `agent` (tool use), `supervisor` (hand-off).

## Next

- [/docs/why_seocho/](/docs/why_seocho/) — product positioning and ontology-first rationale
- [Getting Started](/sdk/getting-started/) — 5-minute walkthrough
- [Ontology Guide](/sdk/ontology-guide/) — schema design, JSON-LD, SHACL
- [API Reference](/sdk/api-reference/) — full method reference
- [Examples](/sdk/examples/) — real-world patterns
- [/docs/files_and_artifacts/](/docs/files_and_artifacts/) — where ontology and runtime files live
