# ADR-0240 — Rust execution ownership and scoped shared evidence

Proposed · 2026-12-18 · [tracking issue #794](https://github.com/tteon/seocho/issues/794)

## Context

Multiple workers may need the same evidence during a single request. Copying a large result into each worker costs memory. Retaining a result keyed by the question alone can silently change the definition, authority or aggregation used. For example, one order line in two stock groups contributes once to order quantity and twice to membership quantity.

## Decision

Target a Rust implementation of the complete runtime, including the CLI, query planner, tool loop, memory, graph execution, ingestion and policy enforcement. Maintain the Python SDK as a compatibility client while callers move. This proposes extending the data plane of ADR-0155 and changing the eventual Python ownership rule in ADR-0163. Each cutover requires its own compatibility evidence. ADR-0234 continues to govern Python modules during that transition. The [execution plan](../execplans/rust-execution-ownership.md) defines the gates.

The first slice is a library. The host authorizes each request and supplies its current scope. Only the existing lifecycle authority in ADR-0239 owns the active pointer and mints tokens. Only the graph writer owns projection writes. An evidence reader observes the pointer. It has no activation or token minting API. A stale compare-and-swap fails in the authority. Authorizing the writer and validating any lease remain independent responsibilities of the control plane. A minimum token alone does not prove live lease ownership.

| Event | Required behavior |
| --- | --- |
| Worker requests an existing result | Resolve identity, permission, purpose, query shape, data snapshot, model and policy again. Compare the complete ontology pointer, including the token. |
| Any required binding is missing | Deny reuse. A caller may start an independent authorized request. |
| A Linux worker attaches a file | Check all write and size seals, length and SHA-256 against an authenticated ticket. Use the safe mapping API on the same descriptor. |
| Access changes during computation | Discard the result on the final observation. Revalidate at any later external commit boundary. |
| A worker exits | The kernel releases its references. Other readers retain their immutable view until they drop it. |

A ticket binds one request. Its digest authenticates the bytes only when the caller authenticates the ticket. A descriptor already delivered can be copied and cannot be revoked. Keep workers within one trust domain, never forward a descriptor to an end user, and destroy workers if retention policy requires it. Evaluation callbacks must be pure. Do not send an answer inside one. The last observation and an external send are separate operations.

## Alternatives and consequences

An in-process reference-counted buffer avoids per-reader mapping overhead. A sealed Linux memory file allows several trusted processes to access one allocation. Both are opt-in library operations. Neither changes existing request routing. A shared writable path adds truncation and substitution hazards. A second active-pointer store would introduce conflicting revisions. Neither is required.

The durable database and policy service still decide what may be shared. The mapping is disposable, limited to 256 MiB per object and verified once per attachment. The host must bound the total number and lifetime of objects. One object per actor limits sharing and avoids accidental reuse across identities. A model version change invalidates reuse even when dimensions match.

A semantic catalog can own a metric definition and its source mapping. A graph query compiler must accept a reviewed relationship direction, grain, typed filters and workspace, then issue a bounded parameterized read. An unsupported definition requires clarification or its existing SQL execution path. Keep graph evidence and catalog answers attributable. Speed alone cannot justify switching an answer path.
