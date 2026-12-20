# Move SEOCHO execution to the Rust workspace


## Purpose / Big Picture


A worker should read an authorized result several times without changing its meaning. The final target is a standalone Rust runtime with equivalent CLI, agent, HTTP and storage behavior. A Python client can keep the existing SDK surface. This plan tracks [#794](https://github.com/tteon/seocho/issues/794) and [ADR-0240](../decisions/ADR-0240-rust-execution-ownership.md).


## Progress


- [x] (2026-12-20) Route scoped sums and edge counts across reviewed partitions. Verify sums on local Bolt.
- [x] Inventory the main checkout at eeb62a8 and identify the existing lifecycle authority.
- [x] Implement immutable local views and sealed Linux shared views. Exercise rotation and four reader processes.
- [x] Port candidate ranking and a typed one-hop graph compiler. Multi-hop planning remains open.
- [x] Run the scoped integer aggregate through a standalone neo4rs reader. The projection writer keeps its existing driver.
- [ ] Move planner selection, response synthesis orchestration, evidence policy and memory publication.
- [ ] Migrate graph and catalog connectors, indexing, extraction and storage adapters.
- [ ] Reproduce CLI, agent tools, tracing, HTTP and SDK compatibility. Verify the standalone install with no interpreter available.


## Surprises & Discoveries

On the first live run a missing workspace followed by another read produced an unexpected Bolt result. Drain each bounded stream before interpreting coverage. With the corrected reader, all 18 synthetic layout, size and scheduling combinations gave the expected sum. Each also withheld the answer for a missing workspace and a revoked grant. See [the test procedure](../GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reproduce-the-live-routing-test). These checks do not measure throughput.


The SDK alone has 316 Python files at the baseline. A native extension alone cannot deliver an independent runtime. The lifecycle crate already supplies revision observations. A safe sealed-file mapping API permits the workspace to retain its unsafe-code prohibition.


## Decision Log


Start with evidence reuse. Keep the established OpenAI Agents SDK, DozerDB graph backend, tracing modes and offline ontology processing working until equivalent replacements pass their tests. A default route change is a separate review. Avoid changing the meaning of existing database pointers to encode query results.


## Outcomes & Retrospective


The first slice exposes an optional Rust API. Separate processes can retain a sealed view after the publishing handle is closed. No SDK traffic is redirected. Memory savings and answer quality remain separate evaluation questions.


## Context and Orientation


Start in rust/crates/seocho-evidence/src/lib.rs. A revision is a current read of the lifecycle pointer joined to an authorized purpose, actor, policy, snapshot, request and model. A ticket binds this revision to an expected length and digest. A view borrows the bytes for one computation. The Linux implementation in src/linux.rs seals a memory file against subsequent writes and resizing.


## Plan of Work


For scoped reporting, keep one immutable manifest in the host. A shard is a disjoint set of facts with one or more equivalent copies. Map each approved shard to its workspace and one authorized pool. Implement the router in rust/crates/seocho-graph, keep the scoped predicates in seocho-query and require exact coverage when merging. Measure the cost of queueing separately from query time before tuning any budget. A stale policy, expired budget or missing observation must suppress the total.


Port one owner at a time from src/seocho, runtime and extraction. Use the existing Python behavior as a comparison until the equivalent Rust executable passes a recorded workload. Match request identity, answer content, row multiplicity, missing evidence, traces and denied actions. Every remaining Python entry point must be classified as a binding, replaced implementation, external dependency or explicit unsupported gap. Keep aliases, typed parameters, graph direction and workspace tests from the query suite. Do not promote an implementation that silently chooses another planner.


## Concrete Steps


From the repository root with Rust 1.94.1, Python 3.12 and the locked CI environment, run the following. The workspace includes a Python binding, so its shared library must be on the loader path when using a standalone Python installation.

    cd rust
    cargo test --locked -p seocho-evidence
    cargo clippy --locked --workspace --all-targets -- -D warnings
    cargo test --locked --workspace
    cd ..
    bash scripts/ci/run_basic_ci.sh


## Validation and Acceptance


On Linux, the four-process test issues a sealed descriptor to each reader. Each must read the original bytes twenty times. The tests must refuse altered bytes, another workspace, changed policy and a fresh token with identical ontology content. The second authorization check must drop results computed during a revocation. The lifecycle suite separately verifies competing writers. Assertions about live behavior require independent service tests. The final gate is a clean standalone deployment, a replay of supported workloads and a rollback drill.


## Idempotence and Recovery


Tests create private temporary databases. Rerun them without touching existing catalogs. On stale context, drop the view and request new evidence. Never retry under an old authorization. During rollout retain the last verified execution route, discard transient objects on rollback and leave durable revisions intact.


## Artifacts and Notes


Keep synthetic cases in rust/crates/seocho-evidence/tests/snapshot.rs. Do not commit raw inputs, caller details or service logs. Record the exact host, service versions and scope for any published timing.


## Interfaces and Dependencies


Revision::observe reads the existing SQLite authority. View::local accepts an immutable allocation. Publication::issue duplicates a sealed Linux descriptor after checking the caller's observation. View::attach verifies it. View::evaluate invokes the host's observation callback twice. The host authenticates both the control channel and workers.


## SEOCHO Evidence Contract


A required slot is a fact needed to answer, such as currency or time range. An ontology signal records which definition guided that decision. A relationship path identifies directed edges supplying the evidence. An evidence bundle groups those facts with their source revision. Missing or disputed bindings must prevent publication when the question depends on them.


## SEOCHO Review Panel


Semantic review requires an equal-answer comparison, including ambiguous aggregation. Engineering review keeps one authority and separates transport from release. Systems review requires comparison with retained local copies as well as sockets. Reject a default mapping change if extra work outweighs the savings.


## Cost, Latency, and Provider Policy


The evidence library calls no model. Report the first transfer separately from repeated fully consumed reads. Measure CPU, faults, proportional memory, p50, p95 and p99 across payloads and reader counts. Record input tokens and tool calls separately when the agent is added. Keep model choice fixed between retrieval arms.

### Read-only evidence workers

Only the authority needs a writable lifecycle backend. Workers open an existing
v2 control database with `PointerReader::open` and call
`Revision::observe_reader` before and after computing a result. Each call
reads the current committed pointer. A missing or invalid database must
stop the read. Reconnect if the control database file itself is replaced.

The handle limits operations on this connection. Deploy workers with separate
OS permissions to prevent them from reopening the file for writes. Keep SQLite
WAL sidecars available to read-only consumers. Host policy must still
authenticate every actor and recheck the data snapshot on release.
