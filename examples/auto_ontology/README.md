# Use SEOCHO with NVIDIA Auto Ontology

SEOCHO runs independently. Your application can call the import audit,
use a metric adapter or expose a reviewed report. Installing either project
does not change Auto Ontology's server, import pipeline or model settings.

| Question | Run | Result |
|---|---|---|
| What can I try without AO? | `uv run --locked --python 3.12 seocho demo` from SEOCHO main | A reviewed definition is reused, then withdrawn |
| What does a term map to? | [Native catalog](#inspect-a-single-auto-ontology-catalog) | Fields and adjacent relationships from one database |
| Which joins survived conversion? | [Import audit](#audit-an-ossie-conversion) | Candidate paths and warnings, no SQL execution |
| Can an agent ask for a current aggregate? | [Metric adapter](#connect-one-metric) | An approved query runs against the host's PostgreSQL view |
| Can two agents use the same report after an import? | [Optional MCP tool](#offer-a-reviewed-report-by-id) | The reader rechecks the roles and runs the approved plan |

Use the same SEOCHO **main** checkout throughout. The published PyPI
0.6.0 wheel lacks `seocho.memory.agent` and `seocho.semantic_layer.ossie_import`.
These examples are experimental. None requires NIM, an LLM or a graph server.

## Inspect a single Auto Ontology catalog

An agent needs to know which column a term represents and whether a
suggested relationship can participate in a join. Start with the synthetic
[catalog](catalog.yaml) in this checkout. These commands stay offline.

```bash
uv run seocho ontology agent catalog --workspace plant --file examples/auto_ontology/catalog.yaml --database workshop
uv run seocho ontology agent catalog --workspace plant --file examples/auto_ontology/catalog.yaml --database workshop --term Sensor
```

```python
from seocho.ontology import OntologyTools

tools = OntologyTools("plant")
source = dict(database_id="workshop", path="examples/auto_ontology/catalog.yaml")
page = tools.catalog(**source)
assert page.ok, page.error
result = tools.catalog(**source, term="Sensor", expected_digest=page.data["catalog_sha256"])
assert result.ok, result.error
print(result.data["term"]["fields"])
for edge in result.data["relationships"]:
    print(edge["kind"], edge.get("use_in_join_paths"))
```

`Sensor.Identifier` maps to `workshop.public.sensors.id`. A grouped join,
a physical foreign key and a semantic foreign key all describe the same
pair of columns. The semantic edge has `join_verified=true` and
`use_in_join_paths=false`. Keep it disabled. All three records are
`discovery_only`. An agent must still resolve the role, check the keys
and obtain approval before using a report. No SQL or graph write occurs.

The output uses [the ontology JSON contract](../../docs/ONTOLOGY_MODULES.md#check-a-batch-from-an-agent).
The first call returns up to 20 term names. Asking for an exact name
returns its fields and up to 20 relationships touching its table. On
each later page pass `next_offset` as `--offset` and `catalog_sha256` as
`--digest`. Pin the digest for term selection too. If you receive
`catalog_changed`, discard **all** previous pages and restart with a
bounded retry count. For many queries prefer one authorized local export.
Each online call reads a full export.

The projection digest covers the database ID, mapped names, primary keys,
attributes, grouped join columns, foreign keys and semantic evidence flags.
An edit to join columns changes the digest. Descriptions, generated document
IDs below the database, samples and embedded SQL are excluded. This is
neither a source data revision nor an approved plan. Recheck result
freshness and permissions separately.

### Operator-controlled API preview

Auto Ontology owns its PostgreSQL catalog. SEOCHO requests a native YAML
document through [the export API](https://github.com/NVIDIA/auto-ontology/blob/6fd52f0a/skills/nvidia-ontology-management/SKILL.md#L119-L121).
It needs no access to the internal tables. There is no background sync.
The [export service](https://github.com/NVIDIA/auto-ontology/blob/6fd52f0a/auto_ontology/server/model_interchange/service.py#L99-L119)
can contact **every configured source** to determine SQL dialects even
when you select one database. Its [DAL reads](https://github.com/NVIDIA/auto-ontology/blob/6fd52f0a/auto_ontology/dal/model_interchange.py#L495-L505)
may overlap edits. A digest cannot prove atomicity. For reproducible work
capture during a quiet window and review the resulting snapshot.

For a controlled deployment, the host supplies all five variables below.
Use a trusted HTTPS origin without a path. Numeric loopback HTTP is for
local testing. Keep the export credential and all five settings outside
model arguments. Bind each invocation to a workspace and authorized
database in the host. A workspace label cannot authenticate a caller.

| Variable | Host value |
|---|---|
| `SEOCHO_AO_URL` | Auto Ontology origin |
| `SEOCHO_AO_API_KEY` | Secret with `modelInterchange:export` permission |
| `SEOCHO_AO_DATABASE_ID` | One catalog ID allowed for this process |
| `SEOCHO_AO_WORKSPACE` | Matching authorized SEOCHO workspace |
| `SEOCHO_AO_ALLOW_EXTERNAL` | Set to `1` only if source connections are permitted |

```bash
uv run seocho ontology agent catalog --online --workspace "$SEOCHO_AO_WORKSPACE" --database "$SEOCHO_AO_DATABASE_ID"
```

The trusted Python host can call
`tools.catalog(database_id=db_id, base_url=origin, api_key=key, allow_external=True)`.
It must enforce the same allowlist before calling. Lower-level host code can
use `load_catalog` or explicitly call `fetch_catalog` in
`seocho.connectors.auto_ontology`. Do not expose the raw host functions,
arbitrary file paths, environment variables or an unrestricted shell to an
agent. Native YAML can contain SQL, samples and free text in memory.
Even the projected schema names can be sensitive.

The connector sends one `POST /api/model/export` for one database ID with
format `auto_ontology`. It refuses empty scope, redirects, inconsistent
scope and broken references. The supported subset requires at least one
single-table term, simple identifiers and explicit unique IDs. Multi-table
terms, duplicate YAML keys, aliases, explicit tags and unknown fields in
the projected structures fail closed. Limits are 4 MiB, 100,000 YAML nodes,
depth 32 and 32 KiB per serialized agent catalog response. On
`evidence_too_large` inspect the projection in host code. On
`export_denied` check permissions and scope. Never broaden a failed request.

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

### Check one saved calculation

A path can still match after an analyst changes integer division to
fractional division. The path check covers relationships. To check a
calculation too, keep the exact native YAML submitted to AO. A later
conversion can produce different SQL.

Obtain a fresh authorized export and have the operator pair the two
custom analysis IDs. AO can assign a new ID on import. Use the same
workspace, a single database and the same source model revision. In the
environment above, for an orders model, run the following command.

```bash
PYTHONPATH="$AO_ROOT:$PWD/src" "$AO_ROOT/.venv/bin/python" \
  examples/audit_ossie_import.py orders.yaml orders orders order_id \
  --converted submitted.yaml --exported current.yaml \
  --analysis-ids "$SUBMITTED_ANALYSIS_ID" "$SAVED_ANALYSIS_ID"
```

`--converted` uses the retained document in place of a new conversion.
The optional ID check compares SQL text ignoring outer whitespace and the
set of columns declared in `sql_column_is`. It resolves IDs separately to
database, schema, table and column names. Column order can change.

| `analysis_check` | Next step |
| --- | --- |
| `MATCHED_TEXT_AND_COLUMNS` | Inspect the normal relationship result. |
| `SQL_CHANGED` | Review the saved statement, including any formatting edits. |
| `COLUMNS_CHANGED` | Reconcile the declared column references. |
| `UNVERIFIED` | Check missing or ambiguous analysis and column IDs. |

The last three outcomes exit 1 without a candidate path or SQL. The check
does not execute the statement, verify the completeness of its declared
inputs, inspect views or grant permission to reuse a report. A matching
statement can still behave differently on another engine.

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

## Offer a reviewed report by ID

Use this when a second agent needs the **same** approved aggregate with
today's rows. For exploratory questions use AO's existing tools. A model
can select the wrong report even when every ID is valid. For a specific
task, authorize only the report the user requested.

Consider one USD 120 order from a US buyer shipped to Canada. The report
groups by buyer country and filters on shipping to Canada. The correct row
is US 120. Reusing the buyer path for the filter gives no rows. Replacing
both paths with shipping gives CA 120. All three queries can run.

Try the synthetic host contracts from the SEOCHO root without a database.

```sh
uv run --locked --extra dev pytest -q tests/seocho/test_ossie_import.py tests/seocho/test_ao_reports.py
```

For an application that already hosts AO's HTTP MCP server, use a separate
environment. This is an external example tested with [AO at 2c485be](https://github.com/NVIDIA/auto-ontology/tree/2c485bedaf3efd1b0f73eb12bb3472c9a720bae0/mcp).
Upstream support is [under discussion](https://github.com/NVIDIA/auto-ontology/issues/1198).
Set `AO_ROOT` to that checkout. From the SEOCHO root run

```sh
uv venv --python 3.12 .venv-reports
uv pip install --python .venv-reports/bin/python . ./examples/auto_ontology "$AO_ROOT/mcp" 'psycopg[binary]'
```

Pass your own context manager and registered OAuth client ID into the
application's startup code. Keep the returned upstream HTTP client open
for the server's lifetime and close it at shutdown.

```python
from auto_ontology_mcp.config import load_settings
from auto_ontology_mcp.server import build_server
from seocho_ao_memory.reports import register

def build(open_report, client_id):
    server, upstream = build_server(load_settings())
    register(server, open_report, client_id=client_id)
    return server, upstream
```

The new tool accepts only `{"report_id":"sales_ca"}`. It checks AO's
authenticated subject, the configured client and the `openid` scope.
Sign-in alone gives no right to read a report. The host owns the
following callback. Here `host` is your application's access and snapshot
provider, which you must implement.

```python
from contextlib import contextmanager
from seocho_ao_memory.reports import Snapshot

@contextmanager
def open_report(caller, report_id):
    grant = host.authorize(caller, report_id)  # deny by default
    with host.open_readonly_snapshot(grant) as view:
        yield Snapshot(
            scope=grant.scope, report=grant.report, router=view.router,
            db=view.db, data=view.dataset, source=view.ossie,
            converted=view.conversion, exported=view.current_export,
        )
```

- Match the authenticated subject, workspace, task and ID to one host
  entry. Keep the approval key private. Scope both the journal and the
  database role to that reader. Enforce deadlines and response size limits.
- Load the original source and conversion corresponding to the current
  export. Serialize reads with imports or verify a consistent generation
  through context exit. Fail closed if you cannot establish that match.
  PostgreSQL must use a read-only repeatable-read or serializable
  transaction with autocommit off. This alone cannot freeze a remote API.
- See the [registry entry and failure rules](../../docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reuse-an-approved-report-after-import).
  A failed check requires review. Do not retry it via a different tool
  or silently change the role. Omit registration to disable the tool.

## Diagnose missing tables offline

A search can rank a table that only appears in an overflow note. A join
route can name a table before its columns are available. To measure both
events, keep a private list for one episode and copy the context after
each successful catalogue retrieval. No plugin registration is needed.

```python
from seocho.eval.retrieval import Episode, Table, capture_catalog, coverage

key = Episode("demo", "run-1", "case-1", "ordinary", 1)
turns = []

# In the evaluation harness after each retrieve call, using its log ordinal.
turns.append(capture_catalog(
    key, ordinal, database=ctx.database_name, shown=ctx.shown_tables,
    seen=ctx.seen_tables.values(), candidates=ranked_tables,
))

# Only after generation, join the captures to offline annotations.
required = frozenset({Table("shop", "sales", "orders"), Table("shop", "sales", "accounts")})
result = coverage(key, turns, expected_calls=tool_log_count, accepted=[required])
```

Use one database per episode and lowercase schema and table names. Pass
the ordered, scoped candidates as `Table` values or omit them if unavailable.
Supply each valid alternative as a separate complete set. Count retrievals
independently, including failures. Gaps, restarts, and incomplete scope give
`unknown`. A logged zero gives `no_retrieval`. Start a fresh run on restart.

`first_shown` and `first_full` are one-based retrieval numbers. When a
required set never becomes visible, `outside_candidates` means every
alternative lacked at least one table across all captured candidates and
visible names. Otherwise `not_shown` leaves the cause open. Coverage alone
cannot establish why a result was omitted or whether the SQL was correct.
Keep the captures local because names and episode identifiers can be sensitive.

## Offer a semantic report

This optional SDK adapter is experimental. It requires an independent host
choice for model requests. Keep it out of autonomous production dispatch.

A delivery can leave East and arrive in West. For June the fixture has four
departures from East and one arrival there. Both roles count five parcels in
total. A request for "region" needs clarification.

Keep the native export, database connection, policy, role definitions and
review records in the host. The agent sees only a function schema and approved
results. This SDK path uses one current native export. Use the import audit
above when an Ossie conversion also needs reconciliation.

1. Authorize the workspace and database. On every operation open a fresh,
   read-only, repeatable-read PostgreSQL transaction with scoped privileges,
   a trusted search path and a timeout. Supply the matching current
   `AutoOntologyCatalog` and host-approved `Field` and `Sum` mappings to
   `Registry.bind`. It checks physical FK roles and separately declared
   business roles. The latter need enabled, verified evidence on every pair.
   The compiler checks for missing matches across the authorized fact set.
2. Resolve an explicit path per field with `report_paths.resolve`. Have one
   agent propose the plan and another approve it through `Handoff`. Sync
   after each write. Register the resulting key, plan, output types and
   allowed region values as an `ApprovedReport`. Keep publishable labels
   free of physical names. Include required tenant filters in each plan
   and enforce tenant access in the database as well.
3. Bind a new `SemanticReports` to the authenticated reader, router, snapshot
   factory and permitted reports. Send only the output of `schema()` when
   available. Discard the menu when the request ends. Never bind the host
   object directly as a model tool.

```python
# Trusted, structured host request
result = reports.query(
    metric="completed_deliveries", dimension="pickup_region", period="june"
)

# Model-generated JSON goes through invoke. Only the host chooses the
# confirmed record from an independent user action or structured request.
pending = reports.invoke(arguments)
assert pending == {"status": "confirmation_required"}
result = reports.invoke(arguments, confirmed=user_selection)
```

A malformed request, mismatched confirmation or revoked approval yields
`{"error": "report_unavailable"}`. A proposal alone has no data access.
The menu enumerates individual labels. The host checks the full combination.
Do not echo raw tool arguments, errors or private receipt contents.
The optional `fill_roles` helper preserves existing allowed suggestions and
fills unused pair slots in caller-supplied rank order. It never grants access.

### Suggest a role from a business term

Two agents can use the same approved delivery definitions while keeping
their permissions separate. Build each reader's menu on the host. In this
example the host has already reviewed the two June plans and checked the
business terms with the data owner.

```python
from dataclasses import replace
from seocho.semantic_layer.semantic_reports import RoleTerms

# pickup and destination are the two private ApprovedReport records.
choices = (
    replace(pickup, role_terms=RoleTerms(("pickup",), ("origin area", "region"))),
    replace(destination, role_terms=RoleTerms(("destination",), ("arrival area", "region"))),
)
reader = replace(reports, reports=choices)
request = dict(metric="completed_deliveries", period="june")
assert reader.suggest_role(**request, term="region") == {
    "status": "clarification_required"
}
hint = reader.suggest_role(**request, term="origin area")
assert hint == {
    "status": "confirmation_required",
    "arguments": {**request, "dimension": "pickup_region"},
}
```

Map each full path to at most 32 exact terms. A match reads the live
review and checks the full path and required filters in a fresh snapshot.
The preview may check database constraints and coverage. It never runs the
aggregate. Terms stay out of the model schema. Present the canonical choice
to the user. Pass only a separately confirmed record from the current menu
to `invoke`. A second agent must use its own authenticated scope, snapshot
and authorized menu. Never forward consent, SQL or rows. Discard old
suggestions after a correction. Do not use substring matching on prose.

### Run the fixture

The [executable example](../../tests/seocho/test_semantic_reports.py) includes
the host setup, an independent author and checker, two
consumers and a fixed projection. The default tests need no database.

```sh
uv run --locked --extra ci pytest -q tests/seocho/test_semantic_reports.py
```

For the optional integration test create a **new disposable PostgreSQL
database** named `semantic_fixture`. Set `SEOCHO_SEMANTIC_TEST_DSN` to its
connection string with credentials supplied separately. Run from the checkout.

```sh
psql "$SEOCHO_SEMANTIC_TEST_DSN" -v ON_ERROR_STOP=1 -f tests/seocho/fixtures/semantic/deliveries.sql
uv run --locked --extra ci --extra postgres pytest -q tests/seocho/test_semantic_reports.py
```

The fixture deliberately includes a second tenant with overlapping IDs.
The test reads a synthetic native export and real PostgreSQL catalogs.
It does not start an Auto Ontology server. Dispose of the test service
afterward. A row cap cannot bound the cost of checking every match.

### Declared foreign keys in native YAML

The catalog keeps unnamed pairs in `foreign_keys`. A missing or null
`constraint_name` preserves the legacy representation. When the native
export contains named constraints, `foreign_key_groups` contains one entry
per distinct directed key, with a complete `columns` array. Each item pairs
a source column with a target column. The connector uses the constraint
name only within a table pair and does not publish it to agents.

For example, a key on (Tenant, Pickup) must match both columns of
(Tenant, Code). A match on Pickup alone can mix tenants. A shared Tenant
pair may appear in several groups. The import audit and report registry
check a named group as a unit. They still require the independent evidence
for the selected relationship, including the current PostgreSQL constraint
for a physical role. Neither a group nor a model suggestion grants approval.

### Keep a reviewed path across agent sessions

The [pickup adapter](reviewed_pickup.py) uses the
[delivery fixture](../../tests/seocho/fixtures/semantic/deliveries.sql).
Both tenants use the same hub codes. A pickup report needs the tenant and
the pickup code together, even when the user only mentions a region.

1. Fetch the current, authorized Auto Ontology snapshot and a unique DataHub
   entity for the configured URN. Call `candidate(workspace, database_id, entity)`.
   The approval tag makes the definition eligible for review. A host reviewer
   checks its meaning and pins the revision separately.
2. For proposal, review and each read, call `bind_pickup` in a fresh read-only
   repeatable-read transaction. Supply the current definition and the pin from
   the trusted review record. If either source is unavailable, hide the report.
3. Use `Handoff.propose` and `Handoff.approve` with distinct principals. Bind the
   approved report to its host-managed menu and set its `role_terms` to the
   reviewed definition's terms. Bind `SemanticReports` to the actual reader.
   The host must maintain the review records alongside the journal.
4. Give the model only `tool.schema()` when available. Resolve any ambiguity
   with the user. Pass model arguments to `tool.invoke` and independently
   supply the confirmed report. Never accept a confirmation from model text.

A host with a versioned local glossary can skip DataHub and pass its own
`reviewed_definitions={"pickup": revision}` to `Registry.bind`. See the
[memory contract](../../docs/AGENT_MEMORY.md#reuse-an-approved-path-across-agents)
for invalidation and source freshness. The connectors do not sync in the background.

Run the service-free checks from the repository root.

```sh
uv run --extra ci pytest -q tests/seocho/test_ao_reports.py tests/seocho/test_semantic_reports.py -k 'definition or registered_pg'
```
