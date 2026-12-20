# Agent Design Specs

SEOCHO can load a YAML agent design spec and compile it into the existing
`AgentConfig` + `ontology_profile` surface.

This keeps the runtime contract small:

- the YAML declares the agent pattern
- the ontology binding is explicit and required
- SEOCHO turns that into normal SDK construction

## Why

Use agent design specs when you want:

- reviewable agent behavior checked into git
- a required ontology slot for every design
- reusable pattern templates for product teams
- a default inquiry contract that semantic/debate/plan/chat surfaces reuse

If the YAML omits the top-level `ontology:` section, or the `ontology:` section
does not declare a binding such as `profile`, `ontology_id`, `package_id`, or
`path`, SEOCHO raises a `ValueError`.

## Supported Patterns

- `planning_multi_agent`
- `reflection_chain`
- `memory_tool_use`

These patterns map to bounded defaults on top of `AgentConfig`. Users can still
override individual fields in the YAML.

## Example

```yaml
name: planning-multi-agent-manufacturing
pattern: planning_multi_agent
ontology:
  required: true
  profile: manufacturing-core
reasoning_cycle:
  enabled: true
  anomaly_sources:
    - unsupported_answer
    - query_diagnostic
agent:
  execution_mode: supervisor
  handoff: true
  routing_policy: thorough
query:
  query_strategy: template
  answer_style: evidence
indexing:
  extraction_strategy: domain
  validation_on_fail: retry
tools:
  - graph_query
```

Load the spec and let SEOCHO build the client:

```python
from seocho import Ontology, Seocho

onto = Ontology.from_jsonld("schema.jsonld")

client = Seocho.from_agent_design(
    "examples/agent_designs/planning_multi_agent_manufacturing.yaml",
    base_url="http://localhost:8001",
    workspace_id="manufacturing-prod",
)
```

Or inspect the compiled config without building the client:

```python
from seocho import load_agent_design_spec

spec = load_agent_design_spec("examples/agent_designs/reflection_chain_manufacturing.yaml")
config = spec.to_agent_config()
print(config.execution_mode)
print(spec.client_kwargs()["ontology_profile"])
```

## Ontology Enforcement

The `ontology:` binding may declare how strictly the binding is honored
during indexing (seocho-snt):

```yaml
ontology:
  required: true
  profile: manufacturing-core
  enforcement: strict   # strict | guided | open (default: guided)
```

- `strict` — closed vocabulary: strict extraction prompt line, no relaxed
  retry, no `Entity`/heuristic fallback, closed validation (endpoint and
  domain/range conformance), chunks with errors rejected. Default
  `indexing.validation_on_fail` becomes `reject`; declaring `relax` or
  `warn` alongside `strict` is rejected as incoherent.
- `guided` — default: the ontology guides extraction; errors warn.
- `open` — admit everything; out-of-vocabulary elements are stamped with
  `_out_of_ontology: "true"` for governance triage. `validation_on_fail:
  reject` is rejected as incoherent.

When extraction fails in guided mode, the indexer may store document
mentions. It sets `fallback_used` and reports `ok=False`. A mention alone
cannot establish an ontology fact such as `WORKS_AT`. The indexer only
folds unknown verbs into `RELATED_TO` when it is the sole relationship
and connects `Entity` to `Entity`. Provenance edges keep their types.
Use strict mode when malformed output must produce no writes.

The value compiles into `AgentConfig.ontology_enforcement` and is applied
by the indexing pipeline via `seocho.EnforcementPolicy`. See
[RUN_SPECS.md](RUN_SPECS.md) for how `seocho run` layers its own
`ontology.enforcement` on top.

The same `reasoning_cycle` block becomes the default for:

- `client.semantic(...)`
- `client.debate(...)`
- `client.plan(...).run()`
- `client.platform_chat(...)`

You can still override it per call by passing an explicit `reasoning_cycle=...`.

## Included Examples

- [planning_multi_agent_manufacturing.yaml](../examples/agent_designs/planning_multi_agent_manufacturing.yaml)
- [reflection_chain_manufacturing.yaml](../examples/agent_designs/reflection_chain_manufacturing.yaml)
- [memory_tool_use_manufacturing.yaml](../examples/agent_designs/memory_tool_use_manufacturing.yaml)
