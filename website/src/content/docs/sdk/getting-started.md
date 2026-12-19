---
title: Getting Started
description: Connect the Python SDK to a test graph and index a document.
---

# Getting Started

For a first run without a graph server or key, try the [offline demo](/docs/quickstart/).

The live examples use a dedicated Neo4j or DozerDB server. Set `NEO4J_URI`
(for example, `bolt://localhost:7687`), `NEO4J_USER`, `NEO4J_PASSWORD` and `MARA_API_KEY` in your
environment. Indexing writes data and model calls can incur charges.

## 1. Install

From [SEOCHO main](https://github.com/tteon/seocho) in a POSIX shell, run

```bash
uv sync --locked --python 3.12 --extra local
source .venv/bin/activate
```

An application that only talks to a running SEOCHO service can use
`uv pip install seocho` and `Seocho(base_url=...)` instead.

## 2. Define your schema

```python
from seocho import Ontology, NodeDef, RelDef, Property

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
```

`Property(str, unique=True)` declares a unique string property. The ontology
drives extraction, query context, validation, and graph constraints from one
declaration.

## 3. Connect

```python
import os
from seocho import Seocho

client = Seocho.local(
    ontology,
    graph=os.environ["NEO4J_URI"],
    neo4j_user=os.environ["NEO4J_USER"],
    neo4j_password=os.environ["NEO4J_PASSWORD"],
)
```

## 4. Index data

```python
# Single text
client.add("Marie Curie worked at the University of Paris.")

# From files
client.index_directory("./my_data/")

# Batch
client.add_batch([
    "Apple CEO Tim Cook announced new AI features.",
    "Samsung's Jay Y. Lee met with NVIDIA's Jensen Huang.",
])
```

## 5. Query

```python
print(client.ask("Where did Marie Curie work?"))

# With auto-retry for hard questions
print(client.ask("Which companies are involved in chip supply?",
                 reasoning_mode=True, repair_budget=2))
```

## 6. Inspect extraction

```python
# Preview what gets extracted (without writing)
result = client.extract("Elon Musk is the CEO of Tesla and SpaceX.")
print(result)

# Check quality
scores = ontology.score_extraction(result)
print(f"Quality: {scores['overall']:.0%}")
```

## 7. Save your schema

```python
ontology.to_jsonld("schema.jsonld")   # commit this to version control
ontology = Ontology.from_jsonld("schema.jsonld")  # load it back
```

See [`/docs/files_and_artifacts/`](/docs/files_and_artifacts/) for where
`schema.jsonld`, graph data, rule profiles, semantic artifacts, and traces
actually live on disk.

## 8. Use domain-specific prompts

When you move from `Seocho.local(...)` to an explicit graph store and LLM
backend, you can also choose domain prompts:

```python
from seocho.query import PRESET_PROMPTS

client = Seocho(
    ontology=ontology,
    graph_store=store,
    llm=llm,
    extraction_prompt=PRESET_PROMPTS["finance"],  # or: legal, medical, research
)
```

## 9. Share the Result Over HTTP

If you want teammates to use the same SDK-authored setup through HTTP client
mode, export a portable runtime bundle and serve it separately:

```python
bundle = client.export_runtime_bundle(
    "portable.bundle.json",
    app_name="team-memory-runtime",
    default_database="neo4j",
)
print(bundle.app_name)
```

```bash
seocho serve-http --bundle portable.bundle.json --port 8010
```

## 10. Agent Sessions

Sessions maintain context across multiple indexing and querying operations:

```python
with client.session("research") as sess:
    sess.add("Samsung CEO Jay Y. Lee reported $234B revenue.")
    sess.add("Apple CEO Tim Cook reported $383B revenue.")
    # QueryAgent sees structured context from both documents
    answer = sess.ask("Compare Samsung and Apple revenue")
```

Three execution modes via `AgentConfig`:

```python
from seocho import AgentConfig, AGENT_PRESETS

# Pipeline (default) — deterministic, no LLM reasoning about flow
s = Seocho(ontology=onto, graph_store=store, llm=llm)

# Agent — LLM decides tool execution order
s = Seocho(..., agent_config=AgentConfig(execution_mode="agent"))

# Supervisor + hand-off — auto-routes indexing vs query
s = Seocho(..., agent_config=AGENT_PRESETS["supervisor"])
with s.session("auto") as sess:
    sess.run("Samsung CEO is Jay Y. Lee")    # → IndexingAgent
    sess.run("Who is Samsung's CEO?")        # → QueryAgent
```

## 11. Ontology Merge and Migration

```python
finance = Ontology.from_jsonld("finance.jsonld")
legal = Ontology.from_jsonld("legal.jsonld")

# Merge: combine nodes/relationships
combined = finance.merge(legal)
combined.to_jsonld("combined.jsonld")

# Migration: schema evolution
plan = old_onto.migration_plan(new_onto)
print(plan["summary"])
for stmt in plan["cypher_statements"]:
    print(stmt["cypher"])  # Ready-to-run Cypher
```

## What's Next

| Goal | Link |
|------|------|
| Design a richer ontology | [Ontology Guide](/sdk/ontology-guide/) |
| Full method reference | [API Reference](/sdk/api-reference/) |
| Real-world patterns | [Examples](/sdk/examples/) |
