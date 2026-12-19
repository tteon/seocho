# SEOCHO

**Graph memory for AI agents, with an ontology you can inspect.**

[![PyPI](https://img.shields.io/pypi/v/seocho)](https://pypi.org/project/seocho/)
[![Python](https://img.shields.io/pypi/pyversions/seocho)](https://pypi.org/project/seocho/)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-orange.svg)](https://github.com/tteon/seocho/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Quickstart](QUICKSTART.md) · [Documentation](docs/README.md) ·
[Memory design](docs/AGENT_MEMORY.md) · [Examples](examples/) · [Contributing](CONTRIBUTING.md)

*Who leads Acme Corp?* A directory names Alex Kim. A board note corrects the
record to Jane Park. What should an agent say while its search index still
points to Alex?

SEOCHO gives you a schema for the facts an agent can store, a graph to
query, and tools to inspect the evidence behind an answer. For this
question the relationship matters. A founder can appear in both documents
without being the current CEO.

```text
(Person) ── CEO_OF ──▶ (Company)       Who leads the company?
(Person) ─ FOUNDED ──▶ (Company)       Who started it?
```

## Share a definition across agents

When a team asks for *revenue by region*, whose region counts? One agent
proposes the buyer's region. Another verifies the relationship, unit and
filters. A third can [reuse the reviewed definition](examples/verified_report.py)
for a new year. SEOCHO checks that the approval still holds and SQL
recalculates the total from the current snapshot. Structured follow-ups
need no model call. See the [routing contract](docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reuse-a-reviewed-sql-report).

## See a correction take effect

For a reviewed change to a remembered definition, try [the ontology memory example](examples/agent_memory/ontology_demo.py).
Use [structured facts and evidence queries](docs/AGENT_MEMORY.md#using-the-client)
to check an answer again before another agent reuses it.

Run the [offline example](examples/agent_memory/receipt.py) from a source
checkout with [uv](https://docs.astral.sh/uv/). It needs no API key or database.

```bash
git clone https://github.com/tteon/seocho.git
cd seocho
uv run --locked --python 3.12 python examples/agent_memory/receipt.py
```

```text
r1  graph=1  supported    Alex Kim    directory.md
r2  graph=1  stale        withheld    -
r2  graph=2  supported    Jane Park   board-note.md
```

The example validates a directed relationship, checks the graph's progress
against the required revision, and records the source it used. Its
application code withholds the answer while the graph is behind. The
revisions and graph progress are fixtures. [See the contract and its limits](docs/AGENT_MEMORY.md).

## Try the CLI

With Python 3.12 and uv, start in an empty directory.

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install "seocho[local]"
seocho new hello-seocho
cd hello-seocho
MARA_API_KEY=offline-example seocho run --dry-run
```

Expect **3 notes, 4 node types, 5 relationships and 3 questions**. This
checks the project files and the presence of the provider variable. The
placeholder works only for this offline check.

For a live run, follow [Quickstart step 2](QUICKSTART.md#2-create-and-run-a-project)
to configure a provider and a dedicated DozerDB or Neo4j test database.
`seocho run` writes to the graph and can incur provider charges. Open
`report.md` and compare the first answer with `docs/acme.md` in the
generated project. Look for **Jane Park → CEO_OF → Acme Corp**, the
support status and any missing information.

## Ask from Python and inspect support

Use the generated `schema.yaml` and the live settings above. Start on a
fresh graph if you want an independent SDK run.

```python
import os
from seocho import Ontology, Seocho

client = Seocho.local(
    Ontology.load("schema.yaml"),
    graph=os.environ["NEO4J_URI"],
    neo4j_user=os.environ["NEO4J_USER"],
    neo4j_password=os.environ["NEO4J_PASSWORD"],
    llm="mara/MiniMax-M2.7",
)
try:
    client.add("Jane Park is the CEO of Acme Corp.", database="neo4j")
    result = client.ask_response("Who leads Acme Corp?", database="neo4j")
    envelope = result.answer_envelope or {}
    evidence = envelope.get("evidence_bundle") or {}
    support = envelope.get("support_assessment") or {}
    print(result.response)
    print("Support", support.get("status") or "unreported")
    print("Triples", evidence.get("selected_triples") or [])
finally:
    client.close()
```

Evidence varies by query path. If support is unreported, check the source
before using the answer. For local generation of parameterized Cypher,
see [Text2Cypher](docs/QUERY_ARCHITECTURE.md#text2cypher-in-the-local-sdk).

## Choose an integration

| Goal | Start with | What to check |
|---|---|---|
| Index documents or records | [CLI run specs](docs/RUN_SPECS.md) · [Connectors](docs/CONNECTORS.md) | Source access, stable IDs and relationship direction |
| Embed the engine in an agent | [Local Python SDK](docs/PYTHON_INTERFACE_QUICKSTART.md) | Ontology, database, model and workspace |
| Search and archive memories over HTTP | [Runtime deployment](docs/RUNTIME_DEPLOYMENT.md) · [SDK contract](docs/SDK_CONTRACT.md) | Runtime policy and the scope of the caller |
| Share knowledge between agents | [Memory sharing](docs/MEMORY_SHARING.md) | Private session state and shared graph scope |
| Bring a backend or analytics tool | [Plugin surface](docs/PLUGIN_SURFACE.md) · [Memory design](docs/AGENT_MEMORY.md) | Which component owns each fact and rechecks access |
| Evaluate an indexing or model change | [Compare saved runs](docs/EXPERIMENT_PLATFORM.md) · [Dashboard](docs/EXPERIMENT_DASHBOARD.md) | Same inputs, separate graph targets, evidence and failures |

SEOCHO is **alpha**. DozerDB and the OpenAI Agents SDK are the baseline
runtimes. The [Rust components](rust/crates/) are optional for these examples.
See the [architecture](docs/ARCHITECTURE.md) and [decision log](docs/decisions/DECISION_LOG.md)
for implementation choices.

## Contribute

A useful first contribution is a small example where the answer changes
when a relationship is reversed or a source is corrected. Include the
expected evidence, a test and the command you ran. Keep private documents,
credentials and generated run reports out of Git.

[Contributor guide](CONTRIBUTING.md) · [Repository layout](docs/REPOSITORY_LAYOUT.md) ·
[Agent guide](AGENTS.md) · [Agent workflow](docs/AGENT_WORKFLOW.md) ·
[Workflow](docs/WORKFLOW.md) · [Issue tracking](docs/ISSUE_TASK_SYSTEM.md) ·
[Docs CI](.github/workflows/docs-consistency.yml)

[Report a bug](https://github.com/tteon/seocho/issues/new/choose) ·
[Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
