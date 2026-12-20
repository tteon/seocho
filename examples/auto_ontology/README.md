# Use SEOCHO with NVIDIA Auto Ontology

SEOCHO runs independently. Your application can call the import audit,
install a metric adapter in SEOCHO, or do both. Installing either project
does not change Auto Ontology's server, import pipeline or model settings.

| Question | Run | Result |
|---|---|---|
| What can I try without AO? | `uv run --locked --python 3.12 seocho demo` from SEOCHO main | A reviewed definition is reused, then withdrawn |
| Which joins survived conversion? | [Import audit](#audit-an-ossie-conversion) | Candidate paths and warnings, no SQL execution |
| Can an agent ask for a current aggregate? | [Metric adapter](#connect-one-metric) | An approved query runs against the host's PostgreSQL view |

Use the same SEOCHO **main** checkout throughout. The published PyPI
0.6.0 wheel lacks `seocho.memory.agent` and `seocho.semantic_layer.ossie_import`.
These examples are experimental. Neither requires NIM, an LLM or a graph server.

## Audit an Ossie conversion

Start in the SEOCHO repository root. Use a separate Python 3.12 environment
with the [Auto Ontology server](https://github.com/NVIDIA/auto-ontology)
dependencies, including PyYAML and its pinned NVIDIA Ossie converter.
The example below uses an existing AO checkout with a synced `.venv`.
The audit loads SEOCHO from `src/` for this command only. It uses the host's
dependencies unchanged. This path was checked with [AO server 1.5.0](https://github.com/NVIDIA/auto-ontology/tree/a8bc7ccff4cf03ab056126cd8ff90d9781a3b659).

```bash
export AO_ROOT=/absolute/path/to/auto-ontology
fixture=$(mktemp)
curl -fsSL https://raw.githubusercontent.com/apache/ossie-converters/ba8c7b8eb9be74f46a75c0389f2057f463e7eeb6/ontology/tests/fixtures/specs/AutoOntologyTPCH.yaml -o "$fixture"
PYTHONPATH="$AO_ROOT:$PWD/src" "$AO_ROOT/.venv/bin/python" \
  examples/audit_ossie_import.py "$fixture" OrderLineItem Nation nation_name
```

Expect `AMBIGUOUS_PATH`, three candidates and `"selected": null`. A
customer's country and a supplier's country answer different questions.
Show the choices to a reviewer. Keep their choice for that reference,
then validate the keys and scope before compiling a report.

Without `--exported` the audit sees only the conversion. A false
`projection_changed` does **not** verify a running server. Add
`--exported path/to/matching-export.yaml` to compare an authorized native
export. `UNVERIFIED_FK` is expected without a database connection. The
[import contract](../../docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#check-imported-ossie-roles-before-report-lookup)
covers key checks, binding and invalidation. Use trusted local inputs.
The JSON can expose private schema details.

## Use a reviewed relationship

A host can map verified single-key relationships from its current export
to a [reviewed SQL path](../../docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#infer-a-relationship-and-check-alternatives).
Check the physical keys and the direction of each named role before approval.
The [offline helpdesk example](../reviewed_inference.py) shows how to bind
one agent question and test a shortcut on a separate graph slice.
AO continues to own import and export. The host supplies the mapping and
access policy. Composite keys still require the report adapter.

## Connect one metric

Use this path independently of the import audit. The [host example](metric_demo.py)
uses a synthetic catalog and an actual PostgreSQL query. It binds
`Revenue for buyer {entity}?` to the target of `BOUGHT_BY` and a
certified, current `SUM(amount)`. For production the host supplies the
reviewed mapping, authenticated scopes, current permissions and a
restricted read-only connection. Return a fresh psycopg connection with
`autocommit=False`. The adapter declines autocommit connections because
the read-only setting and timeout must apply to the aggregate query.

From the SEOCHO root, install both packages into a separate environment.

```bash
uv venv --python 3.12 .seocho/ao/.venv
uv pip install --python .seocho/ao/.venv/bin/python . "./examples/auto_ontology[demo]"
```

In an **empty disposable database** with an existing `demo_reader` role,
run this setup as the owner. It creates a table solely for the example.

```sql
CREATE TABLE public.demo_sales(workspace_id text, buyer text, amount integer);
INSERT INTO public.demo_sales VALUES
  ('demo','Acme',125), ('demo','Acme',75), ('other','Acme',800), ('demo','Bee',20);
GRANT SELECT ON public.demo_sales TO demo_reader;
```

Supply `SEOCHO_DEMO_DSN` for that reader through your environment, then run

```bash
.seocho/ao/.venv/bin/python examples/auto_ontology/metric_demo.py
```

Expect `supported 200`. The workspace excludes 800 and the buyer excludes
20. Change the synthetic attribute's `certified` to `False` to see
`unsupported None` before any query executes.

The [adapter](seocho_ao_memory/__init__.py) plugs into `OntologyAgent`
through `metrics=`. Use the AO API's `SqlAttribute` fields, including
`expression`, `certified` and `review_status`. A native interchange
export alone lacks this approval context. Supply only a reviewed term,
attribute, view, key and catalog revision for the exact workspace and
ontology pin. The adapter accepts only `SUM(column)` or `COUNT(column)`.
It checks the definition again after querying. The database enforces
permissions and owns the numbers. A new request reads them again.
