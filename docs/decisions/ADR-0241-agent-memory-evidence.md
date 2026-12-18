# ADR-0241 · Tie an agent answer to authorized memory revisions

- Status: Proposed
- Date: 2026-12-18
- Scope: memory answers and cross-agent reuse
- Related: [structured queries](ADR-0205-structured-engine-axis.md), [Rust execution ownership](ADR-0240-rust-execution-ownership.md)

## Problem

A source corrects a company's leadership. Two agents can retrieve the old
and the corrected note at once. The correct response depends on who can
read each source, when the correction applies and whether the graph has
applied it. Neither the score of a retrieved passage nor a successful
query proves that an answer is supported.

## Proposal

Start with a read-only path for one relationship in one workspace.
Reuse `MemoryRevision`, `ContextEnvelope`, `MemoryUsageReceipt` and
`AnswerReceipt`. Keep the existing authority for writes and projection
progress. The graph is a derived read model. This proposal adds no public
method or wire field.

1. The runtime resolves the principal and the permitted sources. Each
   request carries its own scope, required sequence, ontology fingerprint,
   relationship direction, required slots and policy version.
2. The authoritative store supplies the current revision or a historical
   view with explicit validity and recording cutoffs. If the source gives
   no effective date, preserve that uncertainty. Scope supersession to
   the same claim identity and workspace. Quarantine conflicting assertions
   until a source or reviewer resolves them.
3. Read only from eligible projections. A missing or lagging watermark
   yields `stale`. Revalidate source access before ranking and again
   before disclosure. An access denial returns no claim identifiers.
4. Build a bounded evidence set from authorized source spans and the
   relationships that fill the requested slots. Validate the query before
   execution. Keep a validation refusal distinct from an empty read in
   query diagnostics. When a required slot is absent, withhold that claim.
5. Return an answer and a request-scoped receipt together. A recipient
   must obtain its own authorization before dereferencing any evidence.
   Use an opaque ID and store references separately from text. Apply
   retention rules to both. An archive invalidates dependent cached answers.

## Alternatives and consequences

- Storing a conversation as one shared block is easy to integrate but mixes
  private task state and shared facts. Bound private working memory separately.
- Selecting the last arriving assertion needs only one timeline. It loses
  the difference between a late correction and a new event.
- Waiting for every projection introduces unrelated dependencies. Require
  watermarks only for the targets used by this answer. Record waiting time,
  rechecks and abstentions as costs.

## First release gate

Run in shadow mode on synthetic revisions first. Replay a correction with
one lagging projection, a duplicate write, conflicting sources, a revoked
source and two workspaces that share an entity name. Block promotion on
any unauthorized citation, stale supported answer or mismatched receipt.
Measure incorrect abstentions, model calls and latency against the same
inputs. Require live PostgreSQL and DozerDB evidence before making a
cross-store guarantee. Roll back by disabling the new read path while
keeping the source revisions and existing authorization checks.

The [worked example](../AGENT_MEMORY.md) demonstrates the freshness policy
in application code. It makes no cross-store guarantee.
