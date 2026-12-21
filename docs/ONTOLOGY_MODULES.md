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
