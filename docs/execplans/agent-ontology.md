# Give agents scoped ontology evidence


## Purpose / Big Picture


A caller should be able to check a reading, find its vocabulary and inspect
a table mapping without obtaining raw samples or an executable query.

## Progress


- [x] Reproduce missing external class coverage with the same 28 graphs.
- [x] Exercise a native export against a disposable PostgreSQL catalog.
- [x] Compare the typed SDK and command results, including errors.
- [x] Test the real Rust socket and replay under changed inputs.

## Surprises & Discoveries


An empty database selection requests every database. Auto Ontology exports
can contain samples and SQL. A SHACL pass can have zero applicable targets.

## Decision Log


The research review required a control that changes only the target list.
Seven missing IDs became visible when seven external targets were added.
The engineering review required machine-readable parse errors. The systems
review required hashing exactly the validated bytes. Keep one successful
check in the caller process. Revisit shared validation decisions only with
an authenticated issuer and a revocation protocol.

## Outcomes & Retrospective


A controlled class targeting change isolated the defect. The live worker returned its
IRI with Turtle delimiters. The SDK now exposes the same bare IRI as describe.
Mixed data, changed inputs and disallowed workspaces fail their checks.
The native export adapter adds opt-in discovery. No answer benchmark ran.

## Context and Orientation


The ontology package builds immutable RDF files. An IRI names a class.
SHACL encodes constraints on instances of that class. The Oxigraph binary
is an optional local vocabulary index. Auto Ontology owns SQL metadata.

## Plan of Work


Reuse existing bundle creation. Add typed checks in src/seocho/ontology,
a command family in src/seocho/cli and a scoped reader in src/seocho/connectors.
Keep schema versions separate from validation evidence and from report approval.

## Concrete Steps


From a checkout install the CI and PostgreSQL extras. Run the Python
and Rust gates independently.

    uv sync --locked --extra ci --extra postgres
    bash scripts/ci/run_basic_ci.sh
    cargo test --locked --manifest-path rust/Cargo.toml -p seocho-oxigraph-read-model

## Validation and Acceptance


Compare wire JSON, change data and workspace, use a stale socket and
wrong export scope, and verify zero focus nodes never produce reusable evidence.

## Idempotence and Recovery


Build into a fresh directory and start a private socket per workspace.
A changed artifact requires a new pin. Keep old bundles until readers drain.

## Artifacts and Notes


Only synthetic tests belong in source control. Treat host files and model
exports as sensitive, including their schema names.

## Interfaces and Dependencies


Use the existing core pySHACL and PyYAML packages. The optional Rust
daemon has a scoped protocol. PostgreSQL clients use the postgres extra.
