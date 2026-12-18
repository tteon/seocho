# Finance Compliance Usecase

> **TL;DR** — 6 mock filings + a 6-type finance ontology, ingested with
> `Seocho.local(...)`, then queried with 4 cross-entity questions. Read
> end-to-end in ~5 minutes. Swap in your own filings and ontology.

A complete, runnable example showing how a regulated finance team can turn a
folder of filings, inquiries, incidents, and policy documents into an
ontology-governed knowledge graph — and ask questions that cross entity
boundaries.

This is intentionally small (6 mock documents, 6 entity types) so you can read
it end-to-end in a few minutes, then swap in your own ontology and docs.

## What you get

- `ontology.py` — the starter finance-compliance ontology
  (`Company`, `Regulator`, `Regulation`, `ComplianceIncident`,
  `ControlEvidence`, `Policy`) with six relationships.
- `sample_docs/` — six short mock filings covering a quarterly disclosure,
  a regulator inquiry, an incident, control attestation, board minutes,
  and a policy update.
- `quickstart.py` — ingests the docs into a DozerDB/Neo4j graph and asks
  four cross-entity questions.

## Run it

Use a dedicated test instance. Set `NEO4J_USER` and `NEO4J_PASSWORD` in
the environment for that instance. The example passes these settings to
the local client when present and closes the client even if ingestion fails.

```bash
uv pip install "seocho[local]"
export MARA_API_KEY=...
python examples/finance-compliance/quickstart.py --graph bolt://localhost:7687
```

Swap to another provider:

```bash
export OPENAI_API_KEY=...
python examples/finance-compliance/quickstart.py --graph bolt://localhost:7687 --llm openai/gpt-4o
```

Only ingest (skip Q&A, useful for inspecting the resulting graph):

```bash
python examples/finance-compliance/quickstart.py --graph bolt://localhost:7687 --skip-query
```

Use your DozerDB or Neo4j Bolt endpoint; SEOCHO no longer creates an embedded graph file.

## Example questions the graph answers

- Which regulations is Acme Financial Services subject to, and who enforces
  them?
- What incidents have been reported, and which regulations do they relate to?
- Which control evidence mitigates incident I-2026-007?
- Which policies govern trade surveillance at Acme Financial Services?

The ontology forces the answer into a shape you can audit — each answer
traces back to a typed path in the graph, not a free-text summary.

## Why finance compliance

Compliance teams already think in terms of "which regulation, which control,
which incident, which policy." Those nouns are the ontology. Once they're
declared, every new filing either fits the schema (and enriches the graph)
or fails loudly enough to be fixed. That is the self-benefit: analysts stop
re-reading the same filings and instead query a structured history.

## Contributing

Open a PR that adds:

- A starter ontology for a new domain (e.g. `healthcare-consent`,
  `logistics-supplier-risk`) following the same pattern.
- Additional mock docs for this usecase — we specifically want adversarial
  examples (conflicting incident severities, regulator name aliases,
  overlapping policy versions).
- Real Q&A evaluations against a labeled answer set.

See `docs/USECASES.md` for the broader usecase plan.
