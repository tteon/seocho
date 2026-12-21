# SEOCHO Quickstart

## First run from source

Use the main branch for the current CLI, `seocho.memory.agent` and the
Auto Ontology examples. The published PyPI 0.6.0 wheel lacks these
additions. Use the source instructions below for the development build.

```bash
git clone --depth 1 --branch main https://github.com/tteon/seocho.git
cd seocho
uv run --locked --python 3.12 python examples/library_memory.py
```

An editor records a new curator for Maps. Look for `before-sync stale withheld`
while the reader's graph still contains Lee, then `after-sync supported Kim`
and `previously-known supported Lee`. The example runs offline after installation
and keeps its journal and graph in memory.

From the same directory, choose an example.

| Goal | Command |
|---|---|
| Check a competing path for a helpdesk ticket | `uv run --locked --python 3.12 python examples/reviewed_inference.py` |
| Recompute an approved report from SQLite and then withdraw approval | `uv run --locked --python 3.12 seocho demo` |
| Inspect the SQL routes and model usage | `uv run --locked --python 3.12 python examples/verified_report.py` |
| See a correction while the graph catches up | `uv run --locked --python 3.12 python examples/agent_memory/receipt.py` |
| Change a definition and revalidate a fact | `uv run --locked --python 3.12 python -m examples.agent_memory.ontology_demo` |

The [client example](https://github.com/tteon/seocho/blob/main/docs/AGENT_MEMORY.md#using-the-client)
uses `add(fact=...)` and `ask(evidence=...)`. For an existing NVIDIA Auto
Ontology project, follow the [optional integration guide](https://github.com/tteon/seocho/blob/main/examples/auto_ontology/README.md).
Neither path requires the live document project below.

If `demo` is unknown or `seocho.memory.agent` is missing, run
`uv run --locked --python 3.12 seocho --version` from the checkout root.
The development build starts at `0.7.0.dev0`. If you see `0.6.0`, check
that you cloned the current `main` and are in its directory.

## 1. Install

For the document project, install the local engine in this checkout.
The following shell commands assume a POSIX shell.

```bash
uv sync --locked --python 3.12 --extra local
source .venv/bin/activate
```

## 2. Create And Run A Project

### Inspect the sample offline

```bash
seocho new ../hello-seocho
cd ../hello-seocho
MARA_API_KEY=offline-example seocho run --dry-run
```

The default preset checks for a nonempty environment variable. This example
sets a placeholder for the dry run only. No API call or graph write occurs.
Check the preflight summary against the generated files.

| File | What to check |
|---|---|
| `docs/acme.md` | Jane Park is the CEO of Acme Corp. This is one of three source notes. |
| `schema.yaml` | `CEO_OF` points from Person to Company. There are four node types and five relationships. |
| `seocho.run.yaml` | The first of three questions asks who leads Acme. The expected answer is Jane Park. |

### Connect a test database and provider

Use a disposable DozerDB or Neo4j instance with its own Bolt endpoint.
See [Runtime deployment](docs/RUNTIME_DEPLOYMENT.md) for setup. Load real
`MARA_API_KEY`, `NEO4J_USER` and `NEO4J_PASSWORD` values into the environment
outside the project. Set `NEO4J_URI` to your test endpoint, for example
`bolt://localhost:7687`. Replace the existing `graph:` line in
`seocho.run.yaml` with the following top-level settings.

```yaml
graph:
  uri: ${NEO4J_URI}
  user: ${NEO4J_USER}
  password: ${NEO4J_PASSWORD}
database: neo4j
```

Use `neo4j` only on a dedicated test instance. To use another existing
database, change `database` here and in the Python example below.
For a different provider, change `models.default` in the YAML and `llm`
in Python together. The [run spec guide](docs/RUN_SPECS.md) covers provider
configuration. For example, `zai/glm-5.1` uses `ZAI_API_KEY` and the general
chat-completion endpoint.

```bash
seocho run --dry-run
seocho run
```

The second command writes graph data and can incur model charges. Open
`report.md` in the printed run directory and compare the first answer with
the source note and the relationship direction. Review failures and missing
evidence even when an expected answer matches. Keep `report.json` for
[offline comparisons](https://github.com/tteon/seocho/blob/main/docs/EXPERIMENT_PLATFORM.md).

| Symptom | Next check |
|---|---|
| Missing provider key | Check the variable for the provider selected in `models.default`. |
| Dry run passes but the live connection fails | Verify the Bolt address, credentials and existing database on the test instance. |
| A name matches but the evidence is incomplete | Check indexing failures and the relationship direction in the ontology. |

## 3. The Smallest SDK Example

Use the same directory and live settings. This example adds a note and asks
one question. It writes to the configured graph, so use a fresh test target
if you need an independent run.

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

If the result has no support status or triples, review the source before
accepting the answer. The [local Text2Cypher guide](https://github.com/tteon/seocho/blob/main/docs/QUERY_ARCHITECTURE.md#text2cypher-in-the-local-sdk)
shows where to check a structured query.

## 4. Run A Domain Example

To check an inference without a server, return to the checkout root and run

```bash
uv run --locked --python 3.12 python examples/reviewed_inference.py
```

The requester for ticket 5 works in East. The assignment record says West.
The script prints the path through the requester and a `counterexample`.
Before adopting a rule in your own schema, write down what the path proves
and test one case where a plausible alternative would give a different answer.

To try a sensor reading offline, run `uv run python examples/domain_ontologies.py`.
The example checks which classes and relationships the reading needs.
Use `seocho ontology modules manufacturing --topic sensors` to inspect a source
before including its terms. See the [module guide](https://github.com/tteon/seocho/blob/main/docs/ONTOLOGY_MODULES.md).

## 5. Connect To A Runtime

Use an existing local runtime with access to your test workspace.

```python
from seocho import Seocho

client = Seocho.remote("http://localhost:8001")
try:
    print(client.ask("What do we know about ACME?"))
finally:
    client.close()
```

To start the local UI/API/DozerDB stack from a cloned repository:

```bash
make setup-env
make up
```

Then open:

- UI: `http://localhost:8501`
- API docs: `http://localhost:8001/docs`
- DozerDB browser: `http://localhost:7474`

## Next

| Need | Start here |
|---|---|
| Understand the project | [README.md](README.md) |
| Use your own ontology and files | [docs/APPLY_YOUR_DATA.md](docs/APPLY_YOUR_DATA.md) |
| Connect Notion, Slack, DataHub, Postgres, Neo4j/DozerDB, LangChain, or LlamaIndex | [docs/CONNECTORS.md](https://github.com/tteon/seocho/blob/main/docs/CONNECTORS.md) |
| Learn the Python SDK | [docs/PYTHON_INTERFACE_QUICKSTART.md](docs/PYTHON_INTERFACE_QUICKSTART.md) |
| Run the full platform | [docs/RUNTIME_DEPLOYMENT.md](docs/RUNTIME_DEPLOYMENT.md) |
| See generated files and traces | [docs/FILES_AND_ARTIFACTS.md](docs/FILES_AND_ARTIFACTS.md) |

## Choose the server graphs

The standalone SDK accepts your ontology directly. For the agent server,
the default registry exposes `kgnormal`. An omitted `graph_ids` selects
registered graphs. An explicit empty list returns HTTP 400. A tool reading
a schema or running Cypher must select a database in the resolved scope.

To use a different graph, copy the
[default registry](https://github.com/tteon/seocho/blob/main/extraction/conf/graphs/default.yaml)
to your own configuration file. Set its `graph_id`, `database` and
`ontology_id`. For example, a team with an existing library database could use

```yaml
graphs:
  - graph_id: collections
    database: library
    ontology_id: library
    vocabulary_profile: vocabulary.v2
    description: Collection assignments and their sources.
```

Set `SEOCHO_GRAPH_REGISTRY_FILE` to the absolute path of your file before
starting the server. Inspect `client.graphs()` and pass the registered ID
in `graph_ids`. Registering an alias does not provision a database, grant
access or install a schema. See the [operator guide](https://github.com/tteon/seocho/blob/main/docs/RUNTIME_DEPLOYMENT.md#select-a-graph-registry)
for existing deployments.
