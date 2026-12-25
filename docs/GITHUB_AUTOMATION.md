# GitHub Automation

SEOCHO uses GitHub-hosted automation for CI, docs checks, docs deploy, and
narrow maintainer workflows. Most contributors should start with
`CONTRIBUTING.md`, `AGENTS.md`, and `docs/WORKFLOW.md` before editing this
surface.

This guide intentionally lives under `docs/`, not `.github/README.md`. GitHub
can display `.github/README.md` as the repository overview, which would hide the
product-first root `README.md`.

Basic CI first runs `uv run --locked --isolated seocho demo` on each
supported Python version. The isolated environment has only core dependencies.
The demo must withhold the answer when the reviewer withdraws approval.

Basic CI includes offline checks for the opt-in ontology memory SDK and
authenticated router. It exercises reviewed report reuse and bounded SQL routing
with local SQLite fixtures. It also checks request-local draft isolation and
visibility during optional evidence lookup. Synthetic Ossie and Auto Ontology
documents cover role selection and grouped keys with a simulated catalog.
The semantic report tests check independent confirmation, duplicate arguments,
role evidence and withdrawal. Their PostgreSQL case requires a disposable
fixture and skips by default. Live PostgreSQL and converter checks run separately. The [disposable database check](AGENT_MEMORY.md#isolated-service)
runs separately and requires local Docker images.

## What Belongs In `.github/`

| Path | Purpose |
|---|---|
| `.github/workflows/` | GitHub Actions workflows that run CI, docs checks, docs deploy, and maintainer automation. |
| `.github/codex/prompts/` | Prompt contracts used by scheduled Codex maintenance workflows. |
| `.github/ISSUE_TEMPLATE/` | Public bug, feature, and docs/example intake forms. |
| `.github/PULL_REQUEST_TEMPLATE.md` | PR review envelope matching SEOCHO's public PR contract. |
| `.github/labels.json` | Public issue/PR label taxonomy synced by triage automation. |

Reusable shell or Python logic belongs in `scripts/`, then workflows can call
it. Product documentation belongs in `README.md`, `docs/`, or `website/`.

## Contributor-Facing Checks

| Workflow | Local equivalent | Purpose |
|---|---|---|
| `.github/workflows/ci-basic.yml` | `bash scripts/ci/run_basic_ci.sh` | Required SDK/runtime quality gate across Python 3.10, 3.11, and 3.12. |
| `.github/workflows/rust.yml` | From `rust/` run `cargo clippy --locked --workspace --all-targets -- -D warnings` and `SEOCHO_LIFECYCLE_REQUIRE_PYTHON=1 cargo test --locked --workspace -- --show-output` | Checks Rust, Python lifecycle compatibility and the installed CPython 3.12 extension. |
| `.github/workflows/docs-consistency.yml` | `bash scripts/ci/check-doc-contracts.sh` | Checks repo-side docs contracts. |
| `.github/workflows/docs-site-quality.yml` | `cd website && npm run build` plus site checks | Required docs/site quality gate for the tracked docs site and the live `seocho.blog` mirror contract. |
| `.github/workflows/docs-website-sync-dispatch.yml` | n/a | Dispatches the `tteon/seocho-docs` mirror sync after docs changes land on `main` when `SEOCHO_BLOG_SYNC_TOKEN` is configured. |
| `.github/workflows/discord-updates.yml` | n/a | Posts curated updates to Discord only when a release is published or when manually dispatched. |
| `.github/workflows/triage-metadata.yml` | `python scripts/ci/triage_metadata.py --event <event.json>` | Syncs labels and applies `area-*`, `kind-*`, and `status-*` labels to issues and eligible same-repository PRs. |

If a PR fails here, prefer fixing the source code, docs, or reusable scripts
that the workflow calls before patching workflow YAML.

`run_basic_ci.sh` compiles tracked Python sources and runs Ruff on tracked
Python files and notebook code cells, then runs the curated SDK/runtime pytest set and repository contract
checks. Experiment evidence modules additionally run strict mypy with skipped
legacy imports, plus Ruff E4/E7/E9/F/B/UP/SIM rules. This incremental gate covers
run outcomes, persistence, fingerprints, comparisons and the saved-run CLI; it
does not assert that the entire SDK is strictly typed. The locked `ci` and `dev`
extras include mypy. New tests that cover the curated surface should be added to that script
in the same PR as the behavior change; legacy/live-service tests stay outside
Basic CI until their service dependencies and skip contracts are clean.

The evidence approval test uses a temporary SQLite database and an HTTP
recipient bound to loopback. It checks the jobs committed under each
synthetic policy, including withdrawals that reach the recipient too late.

Docs deployment repeats the in-repo docs quality checks before uploading a
Pages artifact, so a docs source change cannot publish solely because the
Astro build succeeds.

`docs-site-quality.yml` intentionally runs for every PR instead of using path
filters. Required GitHub checks must always be created, otherwise unrelated PRs
can be blocked by a required-but-skipped workflow.

The same gate is available as `make agent-check`. Workspace helper contracts
are covered by `tests/seocho/test_coding_workspace.py`; local receipts remain
untracked. See [Agent Workflow](AGENT_WORKFLOW.md).

### Rust and Python coverage

The `ci` extra includes the OpenTelemetry SDK. Basic CI runs the indexing
metrics and histogram suites together in a separate pytest process. They use
an in-memory reader. If both modules skip because the SDK is missing, pytest
collects no tests and the gate fails. This check requires no live collector.

Basic CI includes offline tests for memory contracts, workspace isolation,
lifecycle leases, shared memory and the Python projection client. The separate
Rust workflow runs on changes under `rust/`, its workflow file and the Python
modules loaded by the lifecycle replay. It also supports manual dispatch.
It uses Rust 1.94.1 and Python 3.12. The current Python writer must run.
The job summary lists runtime skips that Cargo counts as passes, including the
optional historical writer and live Bolt tests when their inputs are absent.

For the wheel check use a clean Python 3.12 virtual environment with
`maturin==1.13.1` installed. From `rust/` run the following commands.

```sh
out=$(mktemp -d)
maturin build --locked -m crates/seocho-core/Cargo.toml -i python -o "$out"
python -m pip install --no-index "$out"/seocho_core-*.whl
python -I crates/seocho-core/python/tests/test_parity.py --require-native
```

The test checks rule output against the same fixtures for both implementations
and exercises batch scoring and matrix reuse through the installed extension.
Run [live projections](../rust/crates/seochod/README.md#live-integration-tests)
and [graph routing](GRAPH_RAG_AGENT_HANDOFF_SPEC.md#reproduce-the-live-routing-test)
separately against disposable databases.

## Contributor Intake

GitHub issue templates collect the minimum information maintainers need:

- bug reports: area, reproduction, expected behavior, actual behavior, environment
- feature requests: problem, proposed shape, acceptance criteria, contribution size
- docs/examples: confusing surface, suggested improvement, validation command
- release checklists: version, release type, validation gates, release notes,
  and `#seocho-updates` Discord announcement draft

The pull request template mirrors the repository PR contract: problem/resulting
behavior, design/compatibility, validation, optional experiment evidence, and
risks/documentation. Maintainers should ask for
exact validation commands before reviewing behavior-changing PRs.

Triage uses the ordinary `pull_request` event for same-repository PRs.
Maintainers label fork and Dependabot PRs manually. The job checks out scripts
from the default branch without persisting credentials. It infers allowed labels
from event metadata and changed filenames and adds them in one API call.
An API failure fails the job. Manual dispatch syncs the label taxonomy only.

## Maintainer Automation

SEOCHO also has narrow maintainer-only automation:

- scheduled Codex maintenance and review workflows open draft PRs only
- comment-based merge accepts only the exact `/go` command from maintainers with
  write-or-higher permission
- docs deployment runs through GitHub Pages when Pages is enabled
- live `seocho.blog` mirror sync is owned by `tteon/seocho-docs`; this
  repository only preflights the presentation contract and dispatches sync
  after source docs land
- Discord update notifications require the `DISCORD_WEBHOOK_URL` repository
  secret and post only releases or manually curated project updates, not
  individual commits or every successful check event
- GraphUserGroup / Ghost and Knowledge OS should own higher-context community
  drafts such as weekly trends, product reviews, job-board opportunities,
  newsletter posts, and digest candidates; the SEOCHO repository workflow
  remains the low-noise release/manual announcement path
- Ghost Admin API automation must stay server-side. Store Ghost Admin API keys,
  Discord webhook URLs, and relay secrets only in GitHub Actions secrets or a
  dedicated server-side secret store.
- Ghost CLI is for self-hosted Ghost install, backup, update, log, and health
  operations. Do not use it as the public content automation path.
- release and Discord community operating rules live in
  `docs/RELEASE_AND_COMMUNITY_OPERATIONS.md`

Detailed schedules, required secrets, PR body contracts, and merge safeguards
are documented in `docs/WORKFLOW.md`.

## Placement Rules

- Add new GitHub Actions workflows under `.github/workflows/`.
- Add Codex prompt contracts under `.github/codex/prompts/`.
- Add or update issue templates under `.github/ISSUE_TEMPLATE/`.
- Keep the pull request template at `.github/PULL_REQUEST_TEMPLATE.md`.
- Update `.github/labels.json` when adding public label vocabulary.
- Put reusable automation helpers under `scripts/ci/` or another appropriate
  `scripts/` subdirectory.
- Do not store generated output, credentials, local state, or personal tool
  configuration under `.github/`.
- Do not add `.github/README.md`; keep the repository overview owned by the
  root `README.md`.
- Keep root hierarchy changes covered by
  `scripts/ci/check-root-hierarchy-contract.sh`.

### Locked experiment environment

Basic CI and scheduled Codex workflows install with `uv sync --locked --extra ci`.
Basic CI exercises native and external SHACL class targets with pySHACL on synthetic RDF graphs.
It also checks the Python client against missing and mismatched Oxigraph scope fields. The Rust workspace tests the server separately.
Basic CI compares ontology agent SDK and CLI responses, exercises scoped
native exports with an in-memory HTTP socket and checks the version registry
before database access. Live Rust and disposable PostgreSQL checks are opt-in.
See [the ontology guide](ONTOLOGY_MODULES.md) for their commands.

The committed `uv.lock` is checked offline before basic CI runs. The Python
version matrix sets `UV_PYTHON` explicitly so `.python-version` remains a local
default. Use [the experiment environment](EXPERIMENT_PLATFORM.md) to reproduce
these checks in an isolated virtualenv.

Experiment evidence CI covers runtime-setting identity, diagnostic redaction,
query interruption checkpoints, degraded indexing, and safe local HTML rendering.
The code-review connector is a separate account-backed service: its usage-limit
comment is not a successful review, regardless of the CI result.

### Python implementation checks

Basic CI binds the documented `Seocho.local` examples to its Python signature
without opening a graph connection or sending a model request.

To reproduce the Ruff gate from the repository root, run

```bash
git ls-files -z -- '*.py' '*.pyi' '*.ipynb' | xargs -0 -r uv run ruff check --select E9,F --
```

Basic CI checks all tracked Python sources and stubs, including tests, scripts,
examples and the Rust conformance harness. Public re-exports must be explicit.
Ruff checks code cells in tracked notebooks without executing them. Untracked
experiments are excluded. The gate also
runs ontology validation, empty graph loads, agent factory and query cache scope
tests alongside the existing regressions (ADR-0234).

The basic CI gate also covers the local experiment dashboard catalog, real
loopback HTTP read boundaries, CLI dispatch, and comparison parity. Browser
interaction checks are recorded separately in the dashboard ExecPlan.
