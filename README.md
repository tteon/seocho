# SEOCHO

**Graph memory for agents that share verified facts and definitions.**

[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-orange.svg)](https://github.com/tteon/seocho/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Quickstart](QUICKSTART.md) · [Auto Ontology](examples/auto_ontology/README.md) ·
[Documentation](docs/README.md) · [Examples](examples/) · [Contributing](CONTRIBUTING.md)

The map collection has a new curator. One agent has read the correction.
Another still sees the old name in the graph. Should it answer?

SEOCHO is a standalone Python SDK. You define the relationships that matter
to your application, who can approve them and which sources count as evidence.
A second agent can check whether its graph has caught up before answering.
It can also reconstruct the answer supported by an earlier revision.

[Inspect a memory-guided query](examples/agent_memory/REVIEW.md) in a local browser and compare SQL or Cypher alternatives.

## Try it without a server

Run the [library example](examples/library_memory.py) with [uv](https://docs.astral.sh/uv/).
It uses an in-memory journal and graph with three scripted roles. You need
only the main checkout and its Python dependencies. The
[PyPI 0.6.0 wheel](https://pypi.org/project/seocho/0.6.0/) predates the agent memory API.

```bash
git clone --depth 1 --branch main https://github.com/tteon/seocho.git
cd seocho
uv run --locked --python 3.12 python examples/library_memory.py
```

```text
original supported Lee
before-sync stale withheld
after-sync supported Kim
previously-known supported Lee
```

When the editor replaces Lee with Kim, the reader withholds the answer
until the graph catches up. Asking what was known at the first revision
still returns Lee.

## Try a different domain

Start with one question that two agents need to answer consistently.
Identify the entity named in the question and the relationship that leads
to the answer.

| Question | Relationship | Evidence to check |
|---|---|---|
| Who curates Maps? | `Person -[CURATES]-> Collection` | Curator assignment |
| Who maintains the build runner? | `Team -[MAINTAINS]-> Service` | Service directory |
| Which office owns this ticket? | `Ticket -[ASSIGNED_TO]-> Office` | Assignment record |

In the library example, `Binding("CURATES", "target", ("Who curates {entity}?",))`
starts from the collection and finds the person. Change the schema, binding,
facts and question together. For example, a service directory could use
`Binding("MAINTAINS", "target", ("Who maintains {entity}?",))` to find a
team from a service name. Grant the reader access to the directory.
The [helpdesk example](examples/reviewed_inference.py) shows why this matters.
The requester works in East, but the ticket is assigned to West.

For a service, [register your own graph](QUICKSTART.md#choose-the-server-graphs).
For a calculation, [run a reviewed SQL report](#reuse-a-reviewed-sql-report).

## Add the vocabulary your question needs

Which sensor measured the temperature on a machine, and in what unit?
Start with the manufacturing profile, then add observations and units.

```bash
uv run seocho ontology modules manufacturing
uv run seocho ontology compose manufacturing --include sosa --include qudt --output plant.yaml
uv run seocho ontology check --schema plant.yaml
```

The [offline example](examples/domain_ontologies.py) checks the same reading
with each selection. [Choose modules or extend your own schema](docs/ONTOLOGY_MODULES.md)
for a library, a care facility, an organization or another domain.

For an agent, [validate a batch and look up a term](docs/ONTOLOGY_MODULES.md#check-a-batch-from-an-agent)
with Python `OntologyTools` or `seocho ontology agent`. Both return the same
JSON fields, including a recovery hint when a check fails.

With NVIDIA Auto Ontology, [inspect a term and its joins](examples/auto_ontology/README.md#inspect-a-single-auto-ontology-catalog)
from one native export. Try the included catalog offline.

## Choose your next step

| I want to… | Start here | What I need |
|---|---|---|
| Explain a relationship and test a competing path | [Helpdesk example](examples/reviewed_inference.py) · [How it works](docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#infer-a-relationship-and-check-alternatives) | The checkout above |
| Reuse a reviewed report | [Python example](examples/verified_report.py) | The checkout above |
| Follow a correction back to its source | [Memory example](#see-a-correction-take-effect) | The checkout above |
| Use NVIDIA Auto Ontology | [Import audit and metric adapter](examples/auto_ontology/README.md) | AO server dependencies for the audit, PostgreSQL for the metric sample |
| Ask about my documents | [Live project](QUICKSTART.md#2-create-and-run-a-project) | Provider access and a dedicated graph database |
| Serve other clients | [HTTP runtime](docs/RUNTIME_DEPLOYMENT.md) | A configured service and access policy |

**Coming from Auto Ontology?** The optional examples run in your host
application. Check which relationship paths survived an Ossie conversion
or [offer a reviewed report by ID](examples/auto_ontology/README.md#offer-a-reviewed-report-by-id)
on your own MCP server. Your application controls access and chooses each
relationship. You can also [offer a semantic report](examples/auto_ontology/README.md#offer-a-semantic-report)
to an agent that should see only approved labels and totals.
[Map a business term to a reviewed role](examples/auto_ontology/README.md#suggest-a-role-from-a-business-term)
when the same tables support several meanings of “region”.

## Reuse a reviewed SQL report

Grouping by origin region and grouping by destination region can yield the same
total. A new agent needs to know which definition the reviewer approved.

```bash
uv run --locked --python 3.12 seocho demo
```

```text
Offline demo | SQLite sample data | three scripted agent roles
Analyst and reviewer agreed on origin region for small sites.
2024  east  200 items  sql
2025  east  30 items  memory_sql_revised
Follow-up by assistant | 2 receipt checks, 0 model calls
Approval withdrawn | answer withheld
```

The analyst and reviewer allow one change, from 2024 to 2025. The
assistant checks the approval before and after running SQL. Once the
reviewer withdraws it, the assistant's copy stops working. This is a
deterministic example with in-memory state. The two rows come from
different years in the same sample database.

[Inspect the Python calls](examples/verified_report.py) ·
[See the schema and review](src/seocho/cli/demo.py) ·
[Read the routing rules](docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reuse-a-reviewed-sql-report)

## See a correction take effect

A directory names Alex Kim as CEO. A board note corrects the record to Jane Park.
Use [structured facts and evidence queries](docs/AGENT_MEMORY.md#using-the-client)
to check an answer again before another agent reuses it.

If a tool acts on the answer later, [check whether the original evidence
still supports the job](docs/AGENT_MEMORY.md#check-an-approval-before-a-tool-acts).
The interactive replay shows which jobs the tool committed.

Run the [offline example](examples/agent_memory/receipt.py) from a source
checkout with [uv](https://docs.astral.sh/uv/). It needs no API key or database.

```bash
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

To inspect a document project, run these commands at the checkout root.

```bash
uv sync --locked --python 3.12 --extra local
source .venv/bin/activate
seocho new ../hello-seocho
cd ../hello-seocho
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
To tailor an explanation to its audience while keeping retrieval unchanged,
see [query context](docs/SDK_CONTRACT.md#query-context-for-local-answers).

## More integrations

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
For a reviewed sum across disjoint datasets, see the
[Rust routing guide](docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#scoped-aggregate-routing).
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
