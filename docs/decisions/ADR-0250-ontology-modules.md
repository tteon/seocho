# ADR-0250 — Choose ontology modules explicitly before extraction

Status — Proposed

## Context

A library relationship query expanded from CURATES to OWNS and CURATES
when the database alias changed. Common prompts included examples from
one industry. A machine log also needs terms from several vocabularies,
and none of those vocabularies establishes how a particular site connects
sensors to its equipment.

## Decision

Select the semantic profile from the declared ontology. Restrict priority
rules to ordering requested relationships. Keep specialized presets available
by explicit selection. Apply discovered constraints from a per-item copy
of the supplied schema or the shipped baseline.

Compose small term projections offline through `seocho.domains`. Identify
reused terms by IRI and record local links separately. Fail on conflicts and
show disconnected groups for review. Use the ordinary native ontology as
the SDK and CLI boundary. See [the user guide](../ONTOLOGY_MODULES.md).

## Consequences

Operators relying on aliases must declare ontology IDs. A schema author
must choose and review connections, version the resulting draft and retain
its source list. A projection covers only the listed terms. It cannot
establish OWL entailments or empirical model quality. No extra runtime
service or new dependency is required.
