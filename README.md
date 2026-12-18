![SEOCHO](docs/assets/banner.png)

# SEOCHO

**Ontology-aligned middleware for agentic graph memory.**

[![PyPI](https://img.shields.io/pypi/v/seocho)](https://pypi.org/project/seocho/)
[![Python](https://img.shields.io/pypi/pyversions/seocho)](https://pypi.org/project/seocho/)
[![Status: Alpha](https://img.shields.io/badge/status-alpha-orange.svg)](https://pypi.org/project/seocho/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

[Quickstart](QUICKSTART.md) · [Documentation](docs/README.md) ·
[Your data & experiments](docs/EXPERIMENT_PLATFORM.md) ·
[Examples](examples/) · [Contributing](CONTRIBUTING.md)

Give SEOCHO a few notes about a company and a schema for people, companies
and products. Ask **“Who is the CEO of Acme Corp?”** and inspect the evidence
for the answer in a saved report. The same ontology guides both indexing and
retrieval.

```mermaid
flowchart TD
    A["Company notes"] --> B["Index with schema.yaml"]
    B --> C[("Graph memory")]
    C --> D["Ask who leads Acme"]
    D --> E["Inspect answer and evidence"]
```

In the sample, look for **Jane Park → CEO_OF → Acme Corp**. A correct name
alone could come from a guess. Check the relationship and compare it with
`docs/acme.md` before accepting the answer.

## Run your first project

Start with the CLI on Python 3.10–3.12 and [uv](https://docs.astral.sh/uv/).
The first check reads local files. The live step uses a model provider and
writes to a graph database.

```bash
uv venv --python 3.12
source .venv/bin/activate
uv pip install "seocho[local]"
seocho new hello-seocho
cd hello-seocho
MARA_API_KEY=offline-example seocho run --dry-run
```

The placeholder applies to that command only. Expect **3 Markdown files,
4 node types, 5 relationships and 3 questions**. Preflight checks that the
provider variable is present. It skips model calls and database connections.

For a live run, use a **dedicated test instance** of DozerDB or Neo4j.
Set `MARA_API_KEY`, `NEO4J_URI`, `NEO4J_USER` and `NEO4J_PASSWORD` in your
shell or secret manager. In the generated `seocho.run.yaml`, replace the
single `graph:` line with this block. The example uses the test instance's
existing default database. If you provisioned a named database, use that
name here and in the SDK example.

```yaml
graph:
  uri: ${NEO4J_URI}
  user: ${NEO4J_USER}
  password: ${NEO4J_PASSWORD}
database: neo4j
```

```bash
seocho run --dry-run
seocho run
```

Open `report.md` in the printed run directory. Read the status and failed
stages first, then inspect each answer's support and missing information.
Use `report.json` for programmatic comparisons. Each live run can incur model
charges. See [Quickstart](QUICKSTART.md) for provider choices, the local
stack and common setup errors.

## What you can do

| Goal | Start here | Prerequisite |
|---|---|---|
| Index files and check answers | [CLI run specs](docs/RUN_SPECS.md) | An ontology, source files and questions |
| Use existing systems as sources | [Connectors](docs/CONNECTORS.md) | Read access to the selected source |
| Embed SEOCHO in a Python service | [Local SDK](#use-the-python-sdk-or-http-runtime) | Graph and model configuration |
| Call an existing service | [Remote SDK](docs/SDK_CONTRACT.md) | A running HTTP runtime and access to its workspace |
| Explore in a browser | [Local stack](QUICKSTART.md#5-connect-to-a-runtime) | Docker Compose, `make setup-env` and `make up` |
| Compare two runs offline | [Experiment platform](docs/EXPERIMENT_PLATFORM.md) | Two saved run directories |

SEOCHO is alpha software. DozerDB and the OpenAI Agents SDK are the baseline
graph and agent runtimes. The CLI and Python SDK own the first-run workflow.
The [Rust workspace](rust/crates/) includes separate components for tasks
such as [graph projection](docs/decisions/ADR-0219-rust-dozer-projection-daemon.md).
The sample runs without a Rust build.

## Use your data and compare changes

Replace the generated `docs/` and `schema.yaml`, and give your questions stable
IDs. Start with a small representative slice of your own corpus. The existing
[connectors](docs/CONNECTORS.md) can materialize external sources as JSONL.

For baseline and candidate runs, keep the input/question set fixed and use
separate prepared graph targets. `--no-track` ensures every input is indexed
without reusing the file-change cache:

```bash
seocho run seocho.run.yaml --no-track --output runs/baseline
# Apply the intended change; configure the candidate's separate graph target.
seocho run seocho.run.yaml --no-track --output runs/candidate

seocho runs compare runs/baseline/RUN_ID runs/candidate/RUN_ID \
  --change source \
  --hypothesis 'The indexing fix reduces failed documents without losing support' \
  --output-dir comparisons/indexing-fix
```

Replace `RUN_ID` with each printed run directory. Comparison is offline. Changed
corpora, missing questions or undeclared conditions prevent aggregate deltas;
individual failures remain visible. Missing cost or evidence data is marked
unavailable. For a model change, declare `--change models` instead.

Browse saved runs, inspect question evidence and compare experiments in the
[local dashboard](docs/EXPERIMENT_DASHBOARD.md):

```bash
seocho runs dashboard ./runs
# Open http://127.0.0.1:8765
```

Export a local, searchable visual report and SEOCHO module map with
`seocho runs view runs/candidate/RUN_ID --output views/candidate.html`.
Add `--baseline` to inspect the saved-run comparison. Module responsibilities
are shown separately from observed execution; no external service is needed.

The [experiment guide](docs/EXPERIMENT_PLATFORM.md) covers failures, fingerprints,
repeatable environments and interpretation. Use [Benchmarks](docs/BENCHMARKS.md)
for research protocols. An answer rate or reference-string match is a proxy;
quality and performance claims require appropriate live evaluation.

## Use the Python SDK or HTTP runtime

Run this from the sample directory with the live environment above. Use a
fresh graph if you want to evaluate the SDK independently of the CLI run.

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
    print(client.ask("Who leads Acme Corp?", database="neo4j"))
finally:
    client.close()
```

Use `Seocho.remote("http://localhost:8001")` for an existing runtime service.
For a local Compose deployment the UI defaults to `http://localhost:8501`.
See the [SDK guide](docs/PYTHON_INTERFACE_QUICKSTART.md),
[SDK contract](docs/SDK_CONTRACT.md) and [backend extension contracts](docs/PLUGIN_SURFACE.md).
Source connectors ingest data. Backend adapters control where SEOCHO executes
queries and stores the graph.

When reusing an answer from another analytics system, keep a reference to
the original source, the definition version and the caller's permitted scope.
Recheck access and freshness at the source before sharing that evidence with
another agent. A workspace name alone cannot grant access to the source.

## Find the right code

| Area | Location |
|---|---|
| SDK and canonical engine | [`src/seocho/`](src/seocho/) |
| Indexing / query | [`src/seocho/index/`](src/seocho/index/) · [`src/seocho/query/`](src/seocho/query/) |
| Runtime shell / compatibility | [`runtime/`](runtime/) · [`extraction/`](extraction/) |
| Tests / runnable examples | [`tests/seocho/`](tests/seocho/) · [`examples/`](examples/) |
| Architecture and decisions | [`docs/`](docs/) · [Decision log](docs/decisions/DECISION_LOG.md) |
| Documentation site | [`website/`](website/) |

The [repository layout](docs/REPOSITORY_LAYOUT.md) explains secondary and local
surfaces. Private datasets, run artifacts and agent/editor state stay out of Git.

## Contribute with a person or coding agent

Start with a reproducible issue and a bounded acceptance criterion. Use
[CONTRIBUTING.md](CONTRIBUTING.md) for setup and review, [AGENTS.md](AGENTS.md)
for the coding contract, and [Agent Workflow](docs/AGENT_WORKFLOW.md) for isolated
task checkouts and handoffs. The [workflow](docs/WORKFLOW.md) and
[issue/task system](docs/ISSUE_TASK_SYSTEM.md) define the delivery and review trail.

```bash
make agent-doctor
make agent-start TASK=issue-123
# Change into the printed checkout, install the locked dev environment, edit/test.
make agent-check
```

Report failures with the smallest safe reproduction and a redacted diagnostic
excerpt. Link related ADRs and before/after evidence in the PR. See
[GitHub Automation](docs/GITHUB_AUTOMATION.md) for required checks, including
[docs consistency](.github/workflows/docs-consistency.yml), and
[release operations](docs/RELEASE_AND_COMMUNITY_OPERATIONS.md) for publishing.

[Report a bug](https://github.com/tteon/seocho/issues/new/choose) ·
[Security policy](SECURITY.md) · [Changelog](CHANGELOG.md) · [MIT license](LICENSE)
