# ADR-0224 — Keep reader preferences in final answer synthesis

Status — Proposed

Refs #145

## Context

An operations lead and an auditor may ask the same question about
delivery times. Adding their goals to the question can change the
relationships the planner selects and the rows it retrieves.

## Decision

Accept optional [query context](../SDK_CONTRACT.md#query-context-for-local-answers)
in the local deterministic engine. Keep preferences separate from the
question and evidence. Include them only in the final user message when
the existing synthesis call has evidence, permits prose and has no
ontology drift block. Preserve direct answers and clarification requests.

## Consequences

Rewriting an already computed answer would add a model call and put
numbers, units and periods at risk. Those answers stay identical across
audiences. When preferences reach the model, prompt length and output
can change. Callers can check `query_context_in_prompt` on the response.

To verify the boundary, hold graph and provider responses fixed. Compare
routes, Cypher, parameters, workspace scope, ordered rows, requests before
synthesis and model call counts with and without preferences. Evaluate
answer quality separately.
