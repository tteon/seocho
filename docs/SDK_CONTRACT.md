# SEOCHO SDK Contract

What `uv pip install seocho` promises, what it explicitly does not, and where
each promise is enforced. This document is the user-facing contract for
fine-grained SDK use — composing `Session`, individual tools, and stores
without going through the HTTP runtime.

This file pairs with `tests/seocho/test_user_facing_edge_cases.py`. Every
⚠️ row in the tables below has a corresponding test class that currently
**characterizes the gap** and should be paired with a public issue or PR before
the fix lands. When a fix lands, the matching test must be updated to assert
the desired behavior.

## Semantic aggregate tools

`seocho.semantic_layer.relationships.Registry.bind` creates a scoped
dataset from approved host definitions, a current Auto Ontology export
and a stable read-only PostgreSQL connection. The host creates the
approval through `Handoff`. In `seocho.semantic_layer.semantic_reports`,
`SemanticReports.schema()` returns an authorized function description
or `None`. Pass model arguments only to `invoke`. A well-formed request
without independent host confirmation returns `confirmation_required`
without opening a data snapshot. Only the host can use `query` directly.

The host may attach `RoleTerms(path, aliases)` to each `ApprovedReport`.
`suggest_role(metric=..., period=..., term=...)` matches one complete term
with Unicode case folding within the exact metric and period. Supply a
structured term of at most 256 characters. Missing and conflicting
matches return `clarification_required` before any memory read. A unique
match requires a fresh preview with the exact ordered dimension path.
Success returns `confirmation_required` and public `arguments`. The host
must still verify the user's current choice independently. An invalid
input, stale path or denied preview yields `report_unavailable`.
Keep the vocabulary private and bind it to the current host menu.
The stored approval attests to the plan. The host owns alias quality.

For functional inference, pass an unpadded entity identifier. SQL proofs and
offline path audits drop trailing ASCII spaces from stored PostgreSQL `CHAR`
identities at each hop. `TEXT` identities retain their exact values. Blank
or otherwise noncanonical `CHAR` identities cannot be used as evidence.
Keep the instance, plan, output allowlist and receipt private.
See the [delivery fixture](../examples/auto_ontology/README.md#offer-a-semantic-report)
and [decision](decisions/ADR-0252-semantic-reports.md).

## Memory operations by client

Local and HTTP clients both expose `add()` and `ask_response()`. Use
[query routing](QUERY_ARCHITECTURE.md#text2cypher-in-the-local-sdk) to
decide which diagnostics to inspect.

| Operation | Local | HTTP |
|---|---|---|
| `get`, `search`, `search_with_context` | Raises `RuntimeError` before any HTTP call | Uses the memory API in the configured workspace |
| `delete(memory_id)` | Raises `RuntimeError` before any HTTP call | Archives a memory |
| `delete_source(source_id)` | Removes indexed source data from the selected graph | Local engine only |

Archiving does not certify permanent removal from all derived stores.
Treat source deletion as a separate, destructive operation. Keep scope and
freshness checks with the application that releases an answer. See
[agent memory and evidence](AGENT_MEMORY.md).

### Reviewed facts

The synchronous facade accepts `FactInput` and `EvidenceQuery` from
`seocho.memory.agent`. These explicit calls require a trusted injected
`ontology_agent` with four scope IDs or a remote service with the ontology
router and authenticated session. They reject mixed indexing, routing and
identity overrides. An injected memory-only client rejects plain writes
and questions. Existing graph and chat clients retain their default routes.

`add(value, fact=...)` returns a committed `Memory` with a slot ID,
revision and journal sequence. A slot is meaningful only within this agent
workspace. Use the agent's archive operation for these slots.
`ask(question, evidence=...)` returns an empty string when support fails.
`ask_response` preserves the status and any receipt in `answer_envelope`.
HTTP and storage errors propagate. See [the example](AGENT_MEMORY.md#using-the-client).

## Query context for local answers

Pass `query_context` by keyword to `Seocho.ask()` or `ask_response()` with
the default local engine (`engine="deterministic"`). For example, an
operations lead may want to know which delays the records can explain.

```python
result = client.ask_response(
    "Explain the change in delivery times.",
    query_context={
        "role": "operations lead",
        "task": "weekly review",
        "focus": ["delays", "missing evidence"],
        "constraints": ["Separate observations from possible causes"],
    },
)
print(result.response)
print(result.answer_envelope.get("query_context_in_prompt"))
```

The SDK can include these preferences in the final user message of an
existing answer synthesis call. It does so only when all three conditions hold.

- The graph returned a nonempty value (including `0` or `False`), or
  vector search or chunk lookup supplied nonblank text.
- The prompt allows prose. A directive to return only a number, name,
  location or list takes precedence.
- The ontology drift policy has not marked the result as blocked.

Direct answers and clarification questions stay unchanged. The SDK makes
no extra model call.

For nonempty context, `query_context_in_prompt` is `True` if the final
prompt included the preferences and `False` if the SDK skipped them.
The flag cannot tell you whether the model followed them. Omitted or
empty context leaves the request unchanged and the flag absent.

You can supply custom keys. Use a mapping with nonblank string keys that
contain no control characters and remain unique after trimming. Values
can be strings, `None`, lists, tuples or nested mappings. The SDK strips
control characters and surrounding whitespace from strings, then removes
blank values, `None` and empty containers recursively. The root counts as
the first of up to four container levels. The normalized compact JSON
with sorted keys must fit in 2,000 characters.

Invalid input raises `ValueError`. HTTP mode, `engine="structured"` and
`evidence=` reject nonempty context with `ValueError` before any query or
transport call. Keep sensitive information out of preferences. The model
receives included text and traces can record it when
`SEOCHO_TRACE_CAPTURE_CONTENT=1`. See [query routing](QUERY_ARCHITECTURE.md#answer-preferences).

## 1. Status legend

| Mark | Meaning |
|------|---------|
| ✅   | Enforced today; test asserts the desired behavior |
| ⚠️   | Gap pinned by a regression anchor; bd issue open |
| 🚧   | Explicit non-goal (not a defect — not promised) |

## 2. Guarantees by surface

### 2.1 Execution mode selection (`Session(agent_config=...)`)

| Guarantee | Status | Test | Issue |
|-----------|:---:|------|-------|
| `execution_mode="pipeline"` is fully deterministic given a fixed LLM | ✅ | `test_session_agent.py` | — |
| `execution_mode="agent"`: tool runtime failures surface as explicit errors | ⚠️ | `TestSilentAgentModeFallback::test_agent_indexing_failure_returns_degraded_dict_without_raising` and `…test_agent_query_failure_returns_pipeline_answer_silently` | seocho-1zck |
| `ask_stream()` in agent mode yields token deltas (not a single full chunk) | ⚠️ | `TestSilentAgentModeFallback::test_ask_stream_yields_single_full_chunk_when_streaming_fails` | seocho-1zck |
| Mode selection is explicit; no silent default to a different mode | ✅ | covered by `Session._execution_mode` property contract | — |

**What this means today:** if you choose agent mode and the agents runtime
fails (LLM down, missing API key, agents SDK import error), the SDK
silently falls back to the pipeline path and returns a `degraded=True`
dict. Your code must inspect `result["degraded"]`/`result["fallback_from"]`
to detect failure. After seocho-1zck lands, agent-mode failures raise.

### 2.2 Query cache (`SessionContext._query_cache`)

| Guarantee | Status | Test | Issue |
|-----------|:---:|------|-------|
| Cache key includes the target `database` (no cross-DB poisoning) | ⚠️ | `TestQueryCacheCrossDatabase::test_cached_answer_leaks_across_databases` | seocho-vncn |
| Cache has a documented TTL (or explicit invalidation hook) | ⚠️ | covered alongside seocho-vncn | seocho-vncn |
| `Session.add()` invalidates relevant cache entries | ⚠️ | (target) | seocho-vncn |

**What this means today:** if you call `sess.ask(q, database="a")` then
`sess.ask(q, database="b")`, you receive `a`'s answer for `b`. Stale
results persist across mutations. Workaround until fix: pass distinct
question strings per database, or construct a fresh `Session` per
database.

### 2.3 Observability (`seocho.tracing`)

| Guarantee | Status | Test | Issue |
|-----------|:---:|------|-------|
| `JSONLBackend` writes are durable and parseable | ✅ | `test_session_agent.py` tracing coverage | — |
| Trace metadata carries `workspace_id` for runtime-aware records | ✅ | per CLAUDE.md §9 | — |

The supported backends are `none`, `console`, `jsonl`, and `otlp`. Backend
readiness and export failures must be checked in the selected exporter; a local
report does not prove collector delivery. See ADR-0172 for the retired backend.

### 2.4 Ontology governance

| Guarantee | Status | Test | Issue |
|-----------|:---:|------|-------|
| Ontology identity hash mismatch is *surfaced* on rule profile reads | ✅ | `TestDriftGateAdvisoryOnly::test_get_rule_profile_returns_mismatch_block_without_raising` | — |
| Ontology identity hash mismatch *blocks* application of profiles/artifacts | ⚠️ | same test (pins advisory-only behavior) | seocho-cimb |
| `Ontology.merge()` preserves identity-hash determinism for `union`/`left_wins`/`right_wins`/`strict` modes | ✅ | `test_ontology.py` | — |

**What this means today:** drift detection is **advisory-only**. Reads
expose `artifact_ontology_mismatch.mismatch=True` but do not block
ingest or rule application. After seocho-cimb lands, apply paths require
either matching hashes or an explicit `force_drift=True` override with
audit trail.

### 2.5 Persistence atomicity (artifact + profile stores)

| Guarantee | Status | Test | Issue |
|-----------|:---:|------|-------|
| Concurrent `approve_semantic_artifact` calls serialize cleanly (no lost updates, no corruption) | ⚠️ | `TestArtifactApprovalRace::test_concurrent_approvals_lose_one_writer_silently` | seocho-35n4 |
| `rule_profile_store` writes are atomic via SQLite | ✅ | `test_rule_constraints.py` | — |

**What this means today:** the artifact store is a JSON-per-file layout
with read-modify-write semantics; concurrent approvals from two clients
can produce (a) a lost-update outcome, (b) a `JSONDecodeError` mid-read
crash, or (c) an on-disk file with corrupted JSON from interleaved
writes. Use the rule profile store pattern (SQLite-backed) for
collision-prone state, or serialize approvals at the application layer
until seocho-35n4 lands.

## 3. Explicit non-goals

These are **not** promised by the SDK and should not be inferred from
its current behavior:

- 🚧 **Automatic recovery from upstream LLM failures** (rate limits, quota,
  timeouts). The SDK propagates these as exceptions; retry/backoff is the
  caller's responsibility.
- 🚧 **Convergence guarantees on agent loops**. The agents SDK governs
  loop termination; SEOCHO does not impose a max-step bound beyond what
  `agent_config` carries.
- 🚧 **Cross-process locking on user-managed stores**. `graph_store`,
  `vector_store`, and any user-supplied persistence are treated as opaque;
  multi-process safety is the user's contract with their store.
- 🚧 **Multi-tenant isolation at the SDK layer**. Per CLAUDE.md §1, this
  is a single-tenant MVP. `workspace_id` is propagated and validated, but
  it is not a security boundary against malicious in-process callers.
- 🚧 **Backwards compatibility on internal modules** (`seocho.agent.*`,
  `seocho.query.*`, anything not re-exported from `src/seocho/__init__.py`).
  Public surface is what `__init__` exposes.

## 4. Reading the test map

Every ⚠️ entry above is enforced by a test in
`tests/seocho/test_user_facing_edge_cases.py`. **Today, those tests pin
the buggy current behavior** so that drift is impossible — you cannot
silently regress further. When a fix lands:

1. Update the matching test to assert the desired contract (the row's
   guarantee text becomes the new assertion).
2. Update this document: flip the row from ⚠️ to ✅, drop the
   "What this means today" caveat.
3. Close the linked public issue or note the resolution in the PR.

The test file is wired into `scripts/ci/run_basic_ci.sh` and runs on
every push and pull request via `.github/workflows/ci-basic.yml`.

## 5. SDK-first usage pattern

Fine-grained SDK control trades framework abstraction for observability
and determinism. The recommended pattern for users who want predictable
behavior **today** (with current ⚠️ rows in mind):

```python
from seocho import Session, AgentConfig

sess = Session(
    ontology=onto,
    graph_store=store,
    llm=llm,
    agent_config=AgentConfig(execution_mode="pipeline"),  # avoids seocho-1zck
    workspace_id="my-ws",
)

# One Session per database avoids seocho-vncn cross-DB cache poison.
result = sess.add(text, database="my-db")

# Inspect degraded markers explicitly until seocho-1zck fix lands.
if result.get("degraded"):
    raise RuntimeError(f"degraded path: {result.get('fallback_reason')}")
```

After the HIGH issues land, this checklist collapses: agent mode raises
on its own, cache is database-scoped, and the user does not need to
inspect dict markers.

## 6. Cross-references

- Test file: `tests/seocho/test_user_facing_edge_cases.py`
- CI wiring: `scripts/ci/run_basic_ci.sh`, `.github/workflows/ci-basic.yml`
- Operating model: `docs/PHILOSOPHY.md`, `docs/ARCHITECTURE.md`
- Related runtime contract: CLAUDE.md §6 (Runtime/API Guardrails)
- Public work tracking: GitHub issues and pull requests

## Execution-result pattern snapshot

`ExecutionResult.agent_pattern` is a stored JSON mapping. If it is empty at
construction, a dictionary in `answer_envelope.agent_pattern` supplies its initial
value; a non-empty explicit argument takes precedence. Later envelope changes do
not mutate this snapshot. Default results can be passed through
`json.dumps(result.to_dict())`. `Seocho`, `AsyncSeocho` and
`ExecutionPlanBuilder` remain importable from `seocho.client` after internal
module separation (ADR-0234).
