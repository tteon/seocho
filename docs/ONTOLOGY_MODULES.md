# Choose the vocabulary for a question

A production log says pump P7 has a sensor. A second log gives its reading as
21.5 degrees Celsius. To answer “Which sensor reported this value and in
what unit?”, a graph needs equipment, observations, quantities and units.

Run these commands from a checkout. They work offline with the core SDK.

```bash
uv run seocho ontology templates
uv run seocho ontology modules manufacturing --topic sensors
uv run seocho ontology compose manufacturing --include sosa --include qudt --output plant.yaml --json > plant-review.json
uv run seocho ontology check --schema plant.yaml
uv run python examples/domain_ontologies.py
```

The draft contains seven node types and six relationships. Follow one reading
through four relationships in the example.

| From | Relationship | To | Defined by |
| --- | --- | --- | --- |
| PieceOfEquipment | HAS_SENSOR | Sensor | Local application |
| Sensor | MADE_OBSERVATION | Observation | SOSA |
| Observation | HAS_QUANTITY_VALUE | QuantityValue | Local application |
| QuantityValue | UNIT | Unit | QUDT |

The example checks the same five nodes and four edges against three closed
schemas. The starter reports eight unknown labels or types. Adding sensors
leaves four. Adding quantities and units as well leaves zero. This measures
coverage of a hand-written record. A correct extraction still needs evidence
for each edge.

## Pick a starting point

The [review of manufacturing ontologies](https://doi.org/10.1007/s10845-024-02425-z)
groups ontologies by the problems they cover and discusses supporting
vocabularies. This catalog applies that idea to a small set of terms.
SEOCHO maintains the selection and the links between vocabularies.

| Domain | Starter | Optional modules to consider |
| --- | --- | --- |
| manufacturing | [IOF Core](https://github.com/iofoundry/ontology/blob/Release_202603/core/Core.rdf) (iof) | sosa, qudt, time, prov, org |
| healthcare | [Care facilities](https://schema.org/MedicalOrganization) (schema-health) | org, time, prov, sosa |
| enterprise | [W3C ORG](https://www.w3.org/TR/vocab-org/) (org) | prov, time |
| library | [Library catalog](https://schema.org/Book) (schema-library) | prov, org, time |

Choose [SOSA](https://www.w3.org/TR/vocab-ssn/) for sensors and observations,
[QUDT](https://qudt.org/doc/2024/09/DOC_SCHEMA-QUDT-v2.1.html) for values and
units, [OWL-Time](https://www.w3.org/TR/owl-time/) for intervals and
[PROV-O](https://www.w3.org/TR/prov-o/) for records and their origins.
Only the starter loads by default. Run `seocho ontology modules --json`
for the complete catalog. A module can be selected outside its recommended
domains.

Each module is a small projection into SEOCHO's native schema. An upstream
term carries its IRI in `sameAs`. Property requirements, endpoint types and
local links are application choices. No standard is downloaded and no OWL
imports or reasoning run. Review local restrictions before sharing a Turtle
export with another reasoner.

## Extend your own model

```python
from seocho import NodeDef, Ontology, P, RelDef
from seocho.domains import compose_domain, list_modules

print(list_modules("manufacturing", topic="sensors"))
site = Ontology("site", nodes={"Pump": NodeDef(properties={"id": P(str, unique=True)})})
draft = compose_domain(
    site,
    include=["sosa", "qudt"],
    links={"MONITORED_BY": RelDef(source="Pump", target="Sensor")},
)
print(draft.components)
print(draft.origins["relationship/MONITORED_BY"])
print(draft.sources["sosa"])
ontology = draft.ontology
assert not ontology.validate()
```

Use `ontology` as the `ontology=` argument in your local `Seocho` client.
Both extraction and query contexts use the selected terms. For a second
local model, pass `extensions={"line": line_ontology}`. The CLI also accepts
local SEOCHO YAML or JSON-LD documents. For files declaring `Pump` and `Line`,
run the following.

```bash
seocho ontology compose --schema site.yaml --extend line.jsonld --include sosa --link PART_OF Pump Line --link MONITORED_BY Pump Sensor --output draft.yaml
```

The base keeps its package ID and version. Give an approved revision a new
version before registering or caching it. Keep the review JSON with your
draft. It records the schema, module sources, the first origin of each term
and groups of labels connected by concrete edges. The YAML alone does not
record module selection. Rebuild from the original inputs to change selections.

## Review before loading

- A catalog link appears only when both participating modules are selected.
  A matching label in an arbitrary file never chooses a link. Use `--link`
  to record a connection supported by your own data.
- Manufacturing plus QUDT alone produces two disconnected groups. For sensor
  readings, include SOSA too. For product dimensions, a local link such as
  `--link HAS_SIZE MaterialProduct QuantityValue` may fit better. Connectivity
  ignores direction, wildcard endpoints and class inheritance. It cannot
  establish a unique or correct route for a query.
- Unknown module IDs, differing definitions for the same term, duplicate IRIs
  under distinct labels, invalid identifiers and unresolved endpoints fail
  composition. Each node needs a unique property. The CLI refuses to overwrite
  an existing YAML draft. The SDK copies definitions before returning them.
- For migration, set the graph registry's `ontology_id` explicitly and select
  any specialized extraction prompt by name. A database rename cannot select
  another semantic profile. Existing named presets remain available.
- The legacy collector now reads all categories by default. If you use its
  source tag, update your mapping to `external_corpus` or `mock_corpus`.
  Set `collector.target_categories` to request a subset.
- Staged extraction uses the declared identity tuple for uniqueness. If your
  existing database has a constraint on just one member, review that
  constraint separately. Loading a new schema never drops it.

## Check a reading against the selected classes

Build a fresh bundle after adding an external class. Both a local
`seocho:Sensor` and a `sosa:Sensor` must carry the required `seocho:id`.
The SHACL export targets both class IRIs on one shape. Each property still
uses its declared SEOCHO path. A sensor typed with both IRIs produces one
violation when its ID is missing.

```bash
uv run seocho ontology bundle build --schema plant.yaml --output plant-v1 --json
echo '<urn:probe> a <http://www.w3.org/ns/sosa/Sensor> .' > missing-id.ttl
uv run seocho ontology rdf-governance --bundle plant-v1 --data missing-id.ttl --json
```

The last command should reject the reading. Previously generated bundles
retain their original shapes and hashes. Rebuild in a new directory and
revalidate before using the new bundle. A conforming result on an unrelated
RDF type alone tells you nothing about sensor coverage.

## Check a batch from an agent

Use the fresh `plant-v1` directory built above. Give the host sole control
over the workspace, files, socket and expected digest. Use local bundles
and data that the host trusts. These tools do not sandbox RDF processing.

```bash
echo '<urn:probe> a <http://www.w3.org/ns/sosa/Sensor> ; <https://seocho.dev/ontology/id> "001" .' > reading.ttl
uv run seocho ontology agent describe --workspace plant --bundle plant-v1
uv run seocho ontology agent validate --workspace plant --bundle plant-v1 --data reading.ttl
```

```python
from seocho.ontology import OntologyTools

tools = OntologyTools("plant")
info = tools.describe("plant-v1")
assert info.ok, info.error
assert "http://www.w3.org/ns/sosa/Sensor" in info.data["targets"]
for _ in range(2):
    result = tools.validate("plant-v1", "reading.ttl", reuse=True)
    if not result.ok:
        print(result.error.code, result.error.hint)
        break
    print(result.data["typed_nodes"], result.data["reused"])
```

The first pass prints `1 False`, the second `1 True`. The default runs a
fresh check. Only the same SDK instance can reuse its last successful opt-in
check. Each call verifies the bundle and hashes the exact input bytes.
The policy records the parser base IRI, Turtle format, RDFS inference and
library versions. Relative terms use a fixed base unless Turtle declares
one. A CLI invocation has no cache from previous processes.

Each command returns one JSON object with `schema_version` set to
`seocho.ontology_agent.v1`, `operation`, `workspace_id`, `ok`, `data` and
`error`. The SDK exposes `to_dict()` and `to_json()`. Exit 0 means success,
1 means an operation failed and 2 means invalid arguments. On failure use
`error.code`, `error.hint` and `error.retryable`. Never retry a rejected
graph unchanged. Command help remains human-readable.

| Code | Action |
|---|---|
| `no_targets` | Provide a nonempty batch with an explicit target type or a declared subclass. |
| `untargeted_subjects` | Type every data subject or separate the batches. |
| `constraint_violation` | Correct the listed property paths and validate again. |
| `invalid_bundle`, `invalid_shapes`, `validation_failed` | Check the files, Turtle syntax and class targets. Rebuild outdated bundles. |
| `bundle_changed`, `scope_mismatch` | Stop and verify the host pin and worker configuration. |
| `ambiguous_term`, `term_not_found` | Choose a known IRI from the intended vocabulary. |
| `socket_unavailable` | Check the worker and retry with a bound on attempts. |

This stricter batch check counts subjects before inference. A subject that
only declares a subclass is schema metadata. Merely appearing as an object
does not make a node a checked record. Domain or range inference alone
cannot establish coverage. Existing `rdf-governance` semantics are unchanged.

### Pin a version across processes

With the `postgres` extra, an operator can install a registry in a dedicated
SEOCHO database. Use a trusted psycopg connection called `conn`. Authorize
workspaces in the host. Use a separate installer role and give readers
schema usage and table SELECT only. Registrars also need INSERT.

```python
from seocho.ontology import OntologyTools, OntologyVersionRegistry

registry = OntologyVersionRegistry(conn, workspace_id="plant")
registry.install()  # Installation step only
pin = registry.register("plant-v1")
saved = registry.resolve(pin["package_id"], pin["version"])
if saved is None:
    raise LookupError("Unregistered vocabulary")
tools = OntologyTools("plant", expected_bundle_sha256=saved["bundle_sha256"])
assert tools.describe("plant-v1").ok
```

The caller manages its outer transaction. At READ COMMITTED, repeated
registration of the same digest succeeds. A conflicting digest raises
`ValueError`. Under stricter isolation retry serialization failures at the
transaction boundary. The table stores version metadata only. Pass
`--bundle-sha256` from a trusted pin on the CLI. Without a pin, callers
follow the current self-consistent bundle. Hashes do not authenticate authors.

### Look up a term in a local worker

From the repository root, create a private directory and a new config.
Start the optional Rust worker in a separate terminal using the same directory.

```bash
mkdir -m 700 plant-worker
uv run seocho ontology agent configure --workspace plant --bundle plant-v1 --socket plant-worker/read.sock --output plant-worker/config.json
cargo run --locked --manifest-path rust/Cargo.toml -p seocho-oxigraph-read-model -- plant-worker/config.json
```

```bash
uv run seocho ontology agent lookup --workspace plant --bundle plant-v1 --socket plant-worker/read.sock --term Sensor
```

The result uses the bare IRI shown by `describe`. The daemon checks the
loaded Turtle bytes. The strict client checks workspace and both digests
even on a miss. A mismatched or legacy worker cannot supply an answer.
The config command refuses to overwrite a file. Change the config and
restart the worker when the version changes. Keep untrusted clients off
the socket.

To exercise the live checks, first make the local Docker image `postgres:16`
available. The test never pulls an image. These checks require Linux, the
PostgreSQL extra and the compiled worker.

```bash
cargo build --locked --manifest-path rust/Cargo.toml -p seocho-oxigraph-read-model
SEOCHO_TEST_REGISTRY_POSTGRES=1 SEOCHO_TEST_OXIGRAPH="$PWD/rust/target/debug/seocho-oxigraph-read-model" uv run --extra ci --extra postgres pytest -q tests/seocho/test_ontology_tools.py tests/seocho/test_ontology_version_registry.py
```

Adjust the binary path when using a custom Cargo target directory.
