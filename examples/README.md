# Examples

Start with [a library correction](library_memory.py) or
[a helpdesk counterexample](reviewed_inference.py). Both run from the
main checkout with local fixtures.

```bash
uv run --locked --python 3.12 python examples/library_memory.py
uv run --locked --python 3.12 python examples/reviewed_inference.py
```

To try your own case, change the entity types, relationship and question
in the library script. Keep the check that an out-of-date reader withholds
its answer. The [quickstart](../QUICKSTART.md) explains how to connect a graph.

## Current map

| Path | Use it for |
|------|------------|
| [`verified_report.py`](verified_report.py) | Run `uv run --locked --python 3.12 seocho demo` from the main checkout. Then inspect the SQL calls and usage. |
| [`auto_ontology/`](auto_ontology/README.md) | Check Ossie conversion paths or plug a reviewed PostgreSQL metric into an agent. Both integrations are optional. |
| [`agent_memory/receipt.py`](agent_memory/receipt.py) | Follow an officer correction through a stale graph and inspect its source. Runs offline. |
| [`run/`](run/) | Config-driven `seocho run` and `seocho sweep` examples. Start here for a CLI-first end-to-end flow. |
| [`connectors/`](connectors/) | Starting point for external-source materialization, custom connector records, and recommended next connectors. |
| [`datahub/`](datahub/) | Round-trip a SEOCHO ontology through a DataHub Business Glossary for non-developer review, then absorb the approved edits. Runs offline; live emit needs Docker. |
| [`finance-compliance/`](finance-compliance/) | A compact domain example with ontology code, sample documents, and a runnable quickstart. |
| [`quickstart.ipynb`](quickstart.ipynb) | The notebook "run everything once" tour: ontology, indexing/agent design YAML, provider comparison, observability. |
| [`bring_your_data.ipynb`](bring_your_data.ipynb) | Plug in your own text files, CSV, or JSON. |
| [`finder/`](finder/) | Advanced FinDER/FIBO tutorial bundle with helper modules and Docker environment. |
| [`observability/`](observability/) | Local telemetry stack examples for traces and metrics. |
| [`mdm/`](mdm/) | Specialized master-data-management walkthroughs. |
| [`teaching/`](teaching/) | Longer-form teaching curriculum, chapter notes, and slide decks. |

## The teaching arc

The three numbered tutorials form a strict-superset stack — each layer adds capability without changing the layer beneath it. Stop at whichever layer is enough for your problem.

| # | Notebook | Layer | What it adds |
|---|----------|-------|--------------|
| 1 | [tutorial_01_vanilla_llm.ipynb](tutorial_01_vanilla_llm.ipynb) | **Vanilla LLM** | `backend.complete(system, user)` over five providers; the instruction-design lever; provider-quirk handling (Kimi temp clamp, JSON-mode fallback, reasoning-content fallback). |
| 2 | [tutorial_02_agent_enhancement.ipynb](tutorial_02_agent_enhancement.ipynb) | **Agent** | Three pillars — tool use (8 typed tools), multi-turn cache (`Session.add/ask/run`), OTLP observability. RoutingPolicy (`fast/balanced/thorough`). Composition patterns: sequential, parallel, supervisor. Adaptive escalation + trace-driven policy selection. |
| 3 | [tutorial_03_ontology_indexing.ipynb](tutorial_03_ontology_indexing.ipynb) | **Ontology** | Replace the hand-written prompt with a versioned schema. Load FIBO Turtle → `seocho.Ontology`. Extend with `merge()`. Diff with `migration_plan()`. Stamp every span with `context_hash`. Pin inferred rules with `ontology_identity_hash`. |

Companion entry points:

| Notebook | When to open |
|----------|------------------|
| [quickstart.ipynb](quickstart.ipynb) | The "run-everything-once" tour: ontology, indexing/agent design YAML, four-provider comparison, observability. |
| [bring_your_data.ipynb](bring_your_data.ipynb) | Plug in your own data — text files, CSV, JSON. Reuse the patterns from tutorials 1–3. |
| [finder/](finder/) | FinDER tutorial bundle — three notebooks (Vector vs Graph RAG, FIBO module impact, network analytics) and a project guide plus their helper modules and Docker env. See [finder/README.md](finder/README.md) for the bundle's index. |

Supporting subtrees:

- `connectors/` — copyable connector config, no-service custom loader, and recommended connector roadmap.
- `finance-compliance/` — compact business-domain quickstart.
- `mdm/` — advanced master-data-management workflow.
- `observability/` — local OpenTelemetry/Prometheus/Tempo support files.
- `teaching/` — longer-form teaching curriculum, slide decks, and chapter notes.

## What each tutorial actually teaches

### Tutorial 1 — the floor

- `create_llm_backend(provider, model)` over OpenAI / xAI / Kimi / DeepSeek / Qwen behind one interface.
- `backend.complete(system, user)` — one primitive, one shape.
- The **instruction-design lever**: same model, three system prompts, three different output shapes (role + scope · JSON-mode constraint · few-shot).
- Why hand-written prompts don't scale → motivates the next layer.

### Tutorial 2 — agents in three pillars

- **Pillar 1, tool use** — the LLM picks among 8 typed tools (extract, validate, score, link, write, text2cypher, execute, search).
- **Pillar 2, multi-turn cache** — `Session` keeps an entity index + query cache; same question = no LLM call.
- **Pillar 3, observability** — JSONL + OTLP spans for every `add() / ask() / run()`, stamped with `user_id` and `workspace_id`.
- **RoutingPolicy** — three named modes (`fast()` 0.55/0r/no-repair · `balanced()` 0.70/1r/1-repair · `thorough()` 0.85/2r/3-repair). Same call, different trace shape.
- **Composition patterns** (§6): sequential basic/advanced · parallel basic/advanced (vote across policies) · supervisor basic/advanced · adaptive escalation (`fast()` → `thorough()` on `degraded`) · trace-driven policy selection (last-N OTLP traces feed the next policy choice).

### Tutorial 3 — schema as compiled context

- Load `examples/datasets/fibo_be_minimal.ttl` with `Ontology.load(...)` or `Ontology.from_ttl(...)` → `seocho.Ontology` (rdflib pre-converts Turtle for owlready2).
- **Section A** — vanilla LLM + ontology: drop `ontology.to_extraction_context()` into the system prompt.
- **Section B** — agent + ontology: `Seocho.local(ontology, ...)` with `compile_ontology_context()` stamping `context_hash` on every span.
- **Section C** — evolution: extend FIBO with a non-FIBO `Product` node via `merge(strategy='union')`; produce a Cypher migration plan with `migration_plan(v1, v2)`; verify that v1 and v2 hashes differ.
- **Rule inference** — `infer_rules_from_graph()` returns a `RuleSet` carrying `ontology_identity_hash`; promotion gates can match / block / require review on hash drift.
- **§8 Why seocho** — the ~1,000 lines of glue (Turtle dispatch, Cypher injection guard, asyncio-in-Jupyter, fallback contract, multi-tenant span metadata, migration diff…) that the SDK absorbs so you don't pay the bill more than once. Includes an honest "when NOT to use seocho" disclaimer.

## The end-to-end contract these tutorials prove

| Field | Set in | Read in |
|-------|--------|---------|
| `context_hash` | `compile_ontology_context()` | every span metadata · `IndexingResult` · `RuleSet` |
| `ontology_identity_hash` | `infer_rules_from_graph()` | `RuleSet` promotion gate |
| `user_id` | `Seocho(user_id=...)` | every span metadata |
| `workspace_id` | `Seocho(workspace_id=...)` | every span metadata + Cypher partition |
| `session_id` | auto, per `s.session(...)` | parent trace ID |
| `degraded` / `fallback_from` / `fallback_reason` | `Session._add_via_agent` on exception | span metadata |

If the FIBO version changes, every artifact tagged with the old hash is traceable as such. **That is the contract.**

## Companion deck

A 14-slide HTML deck rendering the same arc against the **FinDER** financial-QA benchmark (5,703 expert-annotated 10-K queries) and the **FIBO** best-practices guide:

- [`tutorial_slides.html`](tutorial_slides.html) — the arc as taught in these three notebooks.
- [`teaching/seocho_finder_fibo_teaching.html`](teaching/seocho_finder_fibo_teaching.html) — apply that arc to a real benchmark dataset (FinDER) with the FIBO subset shipped here.

Open either with any browser; both use Reveal.js from CDN — no build step.

## Prerequisites

```bash
uv pip install "seocho[local]" python-dotenv jupyter
cp ../.env.example ../.env
```

The notebooks load provider credentials from `../.env`. Tutorial 3 also needs `owlready2` and `rdflib` (the Tutorial 3 setup cell installs them on demand).

- default first run: embedded LadybugDB
- optional production-like path: set both `NEO4J_URI` and `NEO4J_PASSWORD` in `../.env` and the notebook switches to Bolt-backed Neo4j/DozerDB automatically
- if `NEO4J_URI` is present but `NEO4J_PASSWORD` is empty, the notebook keeps using LadybugDB and prints the fallback reason

## Running

```bash
cd examples
jupyter notebook
```

Then open the notebook and run cells top to bottom. All three tutorials are **idempotent** — setup cells install only what's missing, `load_dotenv()` won't override existing keys, `nbformat` validates clean.

## Running the FinDER tutorials in Docker (recommended)

The four FinDER notebooks have a packaged Docker environment with JupyterLab
plus a bundled **Neo4j (DozerDB + apoc + n10s)** for the LPG graph backend.
T1, T3, and T4 talk to Neo4j via Bolt; T2 stays on the embedded LadybugDB; T3's
RDF side uses embedded **owlready2**. Vector search is **LanceDB**.

```bash
# 1. Once: put your OpenAI key in the repo .env
echo 'OPENAI_API_KEY=sk-...' >> ../.env

# 2. Bring up JupyterLab
make tutorials-up
# or: docker compose --project-directory . -f docker/compose.tutorials.yaml up -d --build

# 3. Open JupyterLab (token disabled in this dev image)
open http://localhost:28888/lab/tree/examples
```

What ships:

- `tutorials-jupyter` — JupyterLab on `localhost:8888`. Bind-mounts
  `examples/` and `seocho/` so edits on the host show up live in the container.
- `tutorials-neo4j` — DozerDB 5.26 with `apoc` + `n10s` plugins.
  - **Neo4j Browser:** http://localhost:7474  (login `neo4j` / `tutorialspw`)
  - **Bolt URI:** `bolt://tutorials-neo4j:7687` (container-internal — notebooks read it from `NEO4J_URI`)
  - If something else on the host already binds 7474/7687 (the main
    `make up` stack, a system Neo4j install, or a leftover Docker
    proxy), override `TUTORIALS_NEO4J_HTTP_PORT` /
    `TUTORIALS_NEO4J_BOLT_PORT` in `.env`. `make tutorials-down` is
    usually enough to release stale Docker bindings.
- LanceDB tables, owlready2 SQLite, JSONL traces all live under `./.seocho/`.

Customize via `.env`:

```bash
TUTORIALS_JUPYTER_PORT=8888
TUTORIALS_NEO4J_HTTP_PORT=7474
TUTORIALS_NEO4J_BOLT_PORT=7687
TUTORIALS_NEO4J_PASSWORD=tutorialspw
FINDER_PATH=/workspace/examples/finder/datasets/finder_tutorial_subset.json
```

Useful commands:

```bash
make tutorials-logs     # tail container logs
make tutorials-shell    # bash inside the Jupyter container
make tutorials-down     # stop everything (data persists in ./.seocho)

make tutorials-build    # rebuild the image (no container start)
make tutorials-smoke    # fast import-check for all four notebooks (~10s, no API calls)
make tutorials-pytest   # run the tests/seocho/test_ontology_ttl.py suite in the container
make tutorials-test     # headless nbconvert run of every notebook (needs OPENAI_API_KEY)
```

`tutorials-test` skips `finder_rdf_vs_lpg_evaluation.ipynb` because the OWL
reasoner cell needs a JVM (HermiT) which the slim image doesn't ship; open
that notebook in JupyterLab to run it interactively, or install `default-jre-headless`
in the container first (`make tutorials-shell` then
`apt-get update && apt-get install -y default-jre-headless`).

The bonus *OWL reasoning* cell in Tutorial 3 invokes HermiT (Java). The cell
reports gracefully if no JVM is present in the image; install one with
`apt-get install -y default-jre-headless` inside the container if you want
to run that step.

## Common gotchas

| Symptom | Cause | Fix |
|---------|-------|-----|
| `(none — set at least one *_API_KEY)` | No provider key in env or `.env` | Re-run setup cell, or set via the `getpass` prompt cell |
| `ModuleNotFoundError: No module named 'agents'` | Installed bare `seocho`; agent mode needs `[local]` extra | Re-install with `seocho[local]` |
| `OwlReadyOntologyParsingError` on `.ttl` | owlready2 dispatches Turtle to NTriples parser | Already fixed in 0.3.1+: rdflib pre-converts to RDF/XML |
| `asyncio.run() cannot be called from a running event loop` | Pre-0.3.1 SDK with Jupyter | Upgrade to 0.3.1+ — uses a loop-aware `_run_sync` |
| `degraded=True` / `fallback_from='agent'` | Agent path raised; pipeline picked up | Read `fallback_reason` on the result; common cause: model rate-limit |

## Datasets shipped here

See [`datasets/README.md`](datasets/README.md). Headlines:

- `datasets/tutorial_filings_sample.json` — 10 filings cases, **same eight categories as FinDER** (Financials, Company Overview, Governance, Legal, Risk, Shareholder Return, Accounting, Footnotes). Use for onboarding/smoke; do not publish results as benchmark evidence.
- `datasets/fibo_be_minimal.ttl` — 5 classes / 4 datatype / 2 object properties; every class carries `skos:exactMatch` back to canonical FIBO.
- `datasets/fibo_base.jsonld` · `fibo_minus.jsonld` · `fibo_plus.jsonld` — JSON-LD variants used by `bring_your_data.ipynb`.
