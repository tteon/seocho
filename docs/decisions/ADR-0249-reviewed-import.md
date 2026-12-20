# ADR-0249 — Revalidate an imported report at read time

Status — Proposed

## Context

A buyer's country and a shipping destination can use the same table.
Dropping the buyer route leaves a valid shipping route with a different
meaning. Conversely, a source description may change without affecting
the executable join.

## Decision

Store the reviewed plan through the existing handoff. Keep a separate
host entry identifying the relationship sequence for each occurrence.
On each read, resolve the paths on the current import, require the
matching catalog and export, and confirm the exact reviewed plan and
compiled binding. Preserve the older strict source pins for callers
who need document identity.

Keep HTTP MCP composition in the optional example package. The model
supplies a report ID. The application maps the verified subject to a
permitted task, registry entry, reader policy and transaction. AO and
SEOCHO retain independent default installations.

## Consequences

A reader can obtain changed data without approving new meanings. Reusing
an approval costs a preview and three confirmation checks. The host must
prevent mixing model generations and enforce database access. Allowing
many reports does not determine which one a user intended. A failed
check requires review. Omit registration to roll back.
