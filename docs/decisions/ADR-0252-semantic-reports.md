# ADR-0252 — Require an independent role choice for aggregate tools

Status — Proposed

## Context

A request for completed deliveries by region can mean pickup or destination.
The same fact and directory tables yield two correct SQL programs and two
different answers. A model can guess a valid role for an ambiguous question.
A schema validator accepts either guess.

## Decision

A trusted host supplies a current Auto Ontology export, a read-only
PostgreSQL snapshot and named relationships. Physical roles require
complete, mandatory, validated foreign keys. A host may separately
declare a business role with reviewed evidence, a verified and enabled
semantic witness for every component, a grouped join and a complete target
primary key. Either kind of role respects explicit vetoes. A missing match
anywhere in the scoped fact set stops a registered report.

Keep discovery separate from dispatch. A key budget can retain prior
suggestions and add complete groups where space permits. A suggestion
grants no authority. The existing memory workflow approves the exact
definition. For a model call the host independently confirms the user's
choice of that definition before allowing a fresh read. Neither the
model nor an imported catalog can grant approval.

## Consequences

The host must authorize the snapshot, labels and publishable dimension
values. Compiling and checking one menu can require multiple catalog
lookups. The coverage guard can scan all authorized facts and joins.
A new export digest or changed role invalidates prior reviews, even
for some unrelated changes. The tool returns coarse errors. Keep
operational diagnostics on the trusted side.

The existing Ossie source reconciliation and reviewed import paths
remain separate. Operators can withdraw the approval or stop offering
the optional SDK tool. No schema migration is required.
