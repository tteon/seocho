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
| [`agent_memory/report_schema.py`](agent_memory/report_schema.py) | Reuse a reviewed SQLite report on new rows and stop when a filter's comparison rule changes. |
| [`auto_ontology/`](auto_ontology/README.md) | Check Ossie conversion paths or plug a reviewed PostgreSQL metric into an agent. Both integrations are optional. |
| [`agent_memory/receipt.py`](agent_memory/receipt.py) | Follow an officer correction through a stale graph and inspect its source. Runs offline. |
| [`run/`](run/) | Config-driven `seocho run` and `seocho sweep` examples. Start here for a CLI-first end-to-end flow. |
| [`connectors/`](connectors/) | Starting point for external-source materialization, custom connector records, and recommended next connectors. |
| [`datahub/`](datahub/) | Round-trip a SEOCHO ontology through a DataHub Business Glossary for non-developer review, then absorb the approved edits. Runs offline; live emit needs Docker. |
| [domain_ontologies.py](domain_ontologies.py) | Validate one sensor reading as you add optional vocabulary. |
| [`quickstart.ipynb`](quickstart.ipynb) | The notebook "run everything once" tour: ontology, indexing/agent design YAML, provider comparison, observability. |
| [`bring_your_data.ipynb`](bring_your_data.ipynb) | Plug in your own text files, CSV, or JSON. |
| [`observability/`](observability/) | Local telemetry stack examples for traces and metrics. |
| [`mdm/`](mdm/) | Specialized master-data-management walkthroughs. |
| [`teaching/`](teaching/) | Longer-form teaching curriculum, chapter notes, and slide decks. |

## Try a vocabulary before adding it

Run `uv run python examples/domain_ontologies.py` from the project root.
A pump, sensor, observation, result and unit make one short path. The example
shows which parts the selected modules can represent and prints the term
identifiers. See [Ontology modules](../docs/ONTOLOGY_MODULES.md).

The [quickstart notebook](quickstart.ipynb) uses three short production
records under `manufacturing/sample_docs/`. Its indexing and query cells
need a configured model. Launch Jupyter from `examples/` so that relative
paths to the design files resolve.

## Common gotchas

| Symptom | Cause | Fix |
|---------|-------|-----|
| `(none — set at least one *_API_KEY)` | No provider key in env or `.env` | Re-run setup cell, or set via the `getpass` prompt cell |
| `ModuleNotFoundError: No module named 'agents'` | Installed bare `seocho`; agent mode needs `[local]` extra | Re-install with `seocho[local]` |
| `OwlReadyOntologyParsingError` on `.ttl` | owlready2 dispatches Turtle to NTriples parser | Already fixed in 0.3.1+: rdflib pre-converts to RDF/XML |
| `asyncio.run() cannot be called from a running event loop` | Pre-0.3.1 SDK with Jupyter | Upgrade to 0.3.1+ — uses a loop-aware `_run_sync` |
| `degraded=True` / `fallback_from='agent'` | Agent path raised; pipeline picked up | Read `fallback_reason` on the result; common cause: model rate-limit |
