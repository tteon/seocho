# Choose reusable ontology terms without changing unrelated queries

## Purpose / Big Picture

A curator can ask who maintains a collection even if the database is named after a different industry. An engineer can add sensors and units to a production schema without taking every available class. A domain is the application area. A module is a small set of selected terms from a published vocabulary.

## Progress

- [x] Reproduced unrelated examples in model inputs and a database-dependent query on the original revision.
- [x] Separate specialized defaults from common paths and test their boundaries.
- [x] Compose and validate optional modules offline, document the API and verify the wheel.

## Surprises & Discoveries

The old planner could add OWNS to a CURATES query when only the database changed. Default prompts imposed an unrelated profession. The existing schema format already supports source identifiers through sameAs.

## Decision Log

Use explicit choices and original term identifiers. Keep specialist presets addressable for compatibility. Never download a schema at request time. A local link between vocabularies is an application decision and has no implied standard equivalence.

## Outcomes & Retrospective

A fixed five-node reading produced 8, 4 and 0 closed-schema errors for IOF, IOF with SOSA, then all three with QUDT. A core-only wheel installation round-tripped all 60 recommended subsets across four domains through YAML and JSON-LD. Eight manufacturing subsets included units without observations and reported two disconnected groups. Reopening a saved schema initially lost its graph model in JSON-LD and compared native and serialized property types unequally. Regression tests now cover those failures, identity keys, role hints and range constraints.

The library query retained only CURATES across four database names. The two scripted document examples used domain-neutral fallback instructions. The notebook's offline cells loaded three indexing designs and three agent designs. These checks do not evaluate inference accuracy, live retrieval, service performance or full OWL semantics.

A review case used two sensors with the same reading name. Staging the schema originally emitted a uniqueness constraint on the name alone. The SDK and extraction now generate one constraint on the ordered pair. The recorded driver test covers the emitted statements, independent unique properties, indexes and discovered types. Existing database constraints require a separate migration.

## Context and Orientation

The Python SDK in src/seocho supplies Ontology to prompt generation and query planning. The extraction service manages database configuration. The CLI in src/seocho/cli/ontology.py handles offline drafts.

## Plan of Work

First run a library and a support question through recorded model calls. Remove unrelated terminology from prompts, schema provisioning and routing. Then expose reusable modules through seocho.domains and the ontology command. Reject incompatible definitions and test composition, storage independence and failure handling.

## Concrete Steps

From the root, install with uv sync --locked --extra ci --extra dev. Run the following after each change.

    uv run pytest -q tests/seocho/test_domain_boundaries.py tests/seocho/test_domain_composition.py
    uv run seocho ontology modules manufacturing
    uv run seocho ontology compose manufacturing --include sosa --include qudt
    uv run python examples/domain_ontologies.py
    bash scripts/ci/run_basic_ci.sh

## Validation and Acceptance

Confirm the same relationship query across databases. Confirm only requested classes enter prompts and that invalid combinations produce no draft. Inspect the module list and load the emitted schema in the SDK. Run the tests against the installed wheel.

## Idempotence and Recovery

Composition reads packaged data or an explicit local schema into a fresh object. Use a new output path. Discard a draft to undo composition. No server writes are required.

## Artifacts and Notes

The working example uses synthetic equipment observations. The sources in the catalog identify upstream vocabulary terms, with local restrictions documented separately.

## Interfaces and Dependencies

Use native Ontology, Python resources and the existing YAML loader. Keep the optional paths offline and preserve tenant checks.

## SEOCHO Evidence Contract

An ontology signal is the selected profile in query metadata. Required slots are the entity and relationship a query needs. A relation path is the sequence of edges matching them. The existing evidence bundle retains the selected path, provenance (its sources) and insufficiency (missing evidence). The compiler cannot expand the requested types with an unrelated priority list.

## SEOCHO Review Panel

Semantic validity requires explicit identity and local bridges. Interface stability requires addressable specialist templates and unchanged query contracts. Operational safety requires local deterministic composition with no implicit database administration. Revisit the selection rules if the same query can still change with a storage alias.
