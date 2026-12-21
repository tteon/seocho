# ADR-0251 — Pin the vocabulary separately from checking a graph

Status — Proposed

## Context

A term lookup can succeed on an old vocabulary. Two bundles can have the
same Turtle yet require different properties. SHACL can also report that a
graph conforms when no class applies. An agent needs to tell these cases apart.

## Decision

Use [OntologyTools](../ONTOLOGY_MODULES.md#check-a-batch-from-an-agent)
for trusted, workspace-scoped inputs. Derive the package and version from
the hashed JSON-LD source. Check data subjects before running pySHACL.
Bind optional in-process reuse to the workspace, bundle, data bytes, base
IRI, format, inference mode and library versions. Never accept a saved
validation result from a caller.

Pin a version once in an optional operator-owned PostgreSQL registry.
Validate the pin on each use. A local Oxigraph daemon verifies the Turtle it
loads and reports the configured scope. Protect the socket and keep the
operator responsible for authorizing the caller and provisioning the files.

## Consequences

Even a cache hit reads and verifies the files. Different workers validate
independently. A change to the shapes requires a new pin. Legacy governance
and unscoped socket clients retain their behavior. No registry row or term
match grants permission to read a report.
