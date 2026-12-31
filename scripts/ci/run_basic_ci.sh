#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT_DIR"

# Fail if the committed dependency resolution no longer matches the project.
uv lock --check --offline

git ls-files -z -- \
    'runtime/**/*.py' 'runtime/*.py' \
    'extraction/**/*.py' 'extraction/*.py' \
    'src/seocho/**/*.py' 'src/seocho/*.py' \
    'scripts/ci/*.py' | xargs -0 -r python3 -m py_compile --

# Lint the whole tracked Python tree, including notebook code cells.
git ls-files -z -- '*.py' '*.pyi' '*.ipynb' | xargs -0 -r uv run ruff check --select E9,F --

# Incremental strict typing and broader Python lint at experiment evidence seams.
uv run mypy --cache-dir .seocho/cache/mypy --strict --follow-imports=skip \
  src/seocho/run_redaction.py src/seocho/run_visualization.py src/seocho/run_outcomes.py src/seocho/run_reporting.py \
  src/seocho/run_evidence.py src/seocho/run_comparison.py src/seocho/cli/runs.py src/seocho/dashboard
uv run ruff check --select E4,E7,E9,F,B,UP,SIM \
  src/seocho/run_redaction.py src/seocho/run_visualization.py src/seocho/run_outcomes.py src/seocho/run_reporting.py \
  src/seocho/run_evidence.py src/seocho/run_comparison.py src/seocho/cli/runs.py src/seocho/dashboard

uv run pytest \
  tests/seocho/test_retrieval_evidence.py \
  tests/seocho/test_schema_retry.py \
  tests/seocho/test_execution_result_contract.py \
  tests/seocho/test_datahub_glossary_pull.py \
  extraction/tests/test_semantic_helper_compatibility.py \
  extraction/tests/test_tools.py \
  tests/seocho/test_coding_workspace.py \
  tests/seocho/test_run_evidence.py tests/seocho/test_run_recovery.py tests/seocho/test_run_visualization.py \
  tests/seocho/test_experiment_dashboard.py \
  tests/seocho/test_file_indexer.py \
  extraction/tests/test_runtime_package_aliases.py \
  extraction/tests/test_identity.py \
  extraction/tests/test_policy.py \
  extraction/tests/test_audit.py \
  extraction/tests/test_agent_readiness.py \
  extraction/tests/test_middleware.py \
  extraction/tests/test_memory_service.py \
  extraction/tests/test_runtime_ingest.py \
  extraction/tests/test_semantic_run_store.py \
  extraction/tests/test_semantic_query_flow.py \
  extraction/tests/test_approve_governance_gate.py \
  extraction/tests/test_rule_constraints.py \
  extraction/tests/test_rule_constraints_shim.py \
  extraction/tests/test_vector_store_shim.py \
  extraction/tests/test_basic.py extraction/tests/test_pipeline_canonical_engine.py \
  extraction/tests/test_api_endpoints.py \
  extraction/tests/test_graph_loader.py \
  extraction/tests/test_graph_connector.py \
  extraction/tests/test_graph_connector_workspace.py \
  extraction/tests/test_sdk_client.py \
  tests/seocho/test_client_boundaries.py \
  tests/seocho/test_answer_context.py \
  tests/seocho/test_query_context_contract.py \
  tests/seocho/test_chunk_fallback.py \
  tests/seocho/test_runtime_bundle.py \
  tests/seocho/test_internal_design_seams.py \
  tests/seocho/test_query_proxy_workspace_enforcement.py \
  tests/seocho/test_ontology_context.py \
  tests/seocho/test_session_agent.py \
  tests/seocho/test_stream_async_in_thread.py \
  tests/seocho/test_domain_composition.py \
  tests/seocho/test_ontology_shacl_targets.py \
  tests/seocho/test_auto_ontology_connector.py \
  tests/seocho/test_ontology_tools.py \
  tests/seocho/test_ontology_version_registry.py \
  tests/seocho/test_oxigraph_read_model.py \
  tests/seocho/test_domain_boundaries.py tests/seocho/test_domain_observation.py extraction/tests/test_config_validation.py \
  tests/seocho/test_extraction_category_per_call.py \
  tests/seocho/test_financial_delta_direction.py \
  tests/seocho/test_neo4j_store_close.py \
  tests/seocho/test_response_cache_wiring.py \
  tests/seocho/test_user_facing_edge_cases.py \
  tests/seocho/test_connectors.py \
  tests/seocho/test_cli_parser_contract.py \
  tests/seocho/test_pattern_trace_schema.py \
  tests/seocho/test_cache_simulator.py \
  tests/seocho/test_ontology_import.py \
  tests/seocho/test_operating_layer.py \
  tests/seocho/test_serving_image_hardening.py \
  tests/seocho/test_semantic_query_phase_a.py \
  extraction/tests/test_sdk_evaluation.py \
  tests/seocho/test_agent_memory_contracts.py \
  tests/seocho/test_ontology_lifecycle.py \
  tests/seocho/test_graph_write_workspace_scoped_merge.py \
  tests/seocho/test_seochod_projection.py \
  extraction/tests/test_shared_memory.py \
  tests/seocho/test_agent_design.py \
  tests/seocho/test_benchmarking.py \
  tests/seocho/test_erb_edge_source.py \
  tests/seocho/test_context_arms.py \
  tests/seocho/test_run_arms.py \
  tests/seocho/test_question_set_strata.py \
  tests/seocho/test_bench_annotation.py \
  tests/seocho/test_finder_benchmark_script.py \
  tests/seocho/test_indexing_design.py \
  tests/seocho/test_declared_vocabulary_reaches_extraction.py \
  tests/seocho/test_dedup_scope.py \
  tests/seocho/test_indexing_fallback_honesty.py \
  tests/seocho/test_provider_timeout_defaults.py \
  tests/seocho/test_faiss_vector_store.py \
  tests/seocho/test_faiss_delete.py \
  tests/seocho/test_delete_source_vectors.py \
  tests/seocho/test_llm_backends.py \
  tests/seocho/test_semantic_artifact_lifecycle.py \
  tests/seocho/test_semantic_artifact_durability.py \
  tests/seocho/test_llm_model_override.py \
  tests/seocho/test_model_router.py \
  tests/seocho/test_reflection.py \
  tests/seocho/test_matchmaker.py \
  tests/seocho/test_ontology_context_map.py \
  tests/seocho/test_promotion_boundary_gate.py \
  tests/seocho/test_debate_quorum.py \
  tests/seocho/test_graph_loop_model_routing.py \
  tests/seocho/test_tracing.py \
  tests/seocho/test_observability_wiring.py \
  tests/seocho/test_metrics_never_fail_the_work.py \
  tests/seocho/test_trace_span_context.py \
  tests/seocho/test_observability_contract.py \
  tests/seocho/test_golden_signal_emitters.py \
  tests/seocho/test_cypher_builder.py \
  tests/seocho/test_plan_profile_harvest.py \
  tests/seocho/test_plan_grader_classification.py \
  tests/seocho/test_cypher_builder_ontology_aware.py \
  tests/seocho/test_extraction_engine.py \
  tests/seocho/test_graph_ensure_database.py \
  tests/seocho/test_graph_writer_lww.py \
  tests/seocho/test_agents_runtime_packaging.py \
  tests/seocho/test_finder_eval_helpers.py \
  tests/seocho/test_finder_judge.py \
  tests/seocho/test_finder_synergy.py \
  tests/seocho/test_finder_cache_synergy.py \
  tests/seocho/test_ontology_extraction_firewall.py \
  tests/seocho/test_ontology_lint.py \
  tests/seocho/test_index_coverage.py \
  tests/seocho/test_shacl_enum_range.py \
  tests/seocho/test_ontology_merge_conflicts.py \
  tests/seocho/test_extraction_type_scoring.py \
  tests/seocho/test_ontology_subclass_ttl.py \
  tests/seocho/test_ontology_reasoner.py \
  tests/seocho/test_ontology.py \
  tests/seocho/test_agent_factory_cache.py \
  tests/seocho/test_query_cache_scope.py \
  tests/seocho/test_ontology_iso704_cq.py \
  tests/seocho/test_relationship_direction.py \
  tests/seocho/test_semantic_agents_cypher_escaping.py \
  tests/seocho/test_label_distribution_workspace_scope.py \
  tests/seocho/test_anchor_orientation.py \
  tests/seocho/test_unbound_slot.py \
  tests/seocho/test_query_projection.py \
  tests/seocho/test_text2cypher_literals.py \
  tests/seocho/test_embedding_grounding.py \
  tests/seocho/test_ontology_grounding.py \
  tests/seocho/test_agent_memory_example.py \
  tests/seocho/test_report_schema_example.py \
  tests/seocho/test_evidence_approval.py \
  tests/seocho/test_ontology_agent.py \
  tests/seocho/test_interactive_sql.py \
  tests/seocho/test_ossie_import.py \
  tests/seocho/test_ao_reports.py \
  tests/seocho/test_inference.py \
  tests/seocho/test_verified_sql.py \
  tests/seocho/test_semantic_reports.py \
  tests/seocho/test_reviewed_turn.py \
  tests/seocho/test_semantic_role_sql.py \
  tests/seocho/test_ontology_service.py \
  tests/seocho/test_sdk_guide.py \
  tests/seocho/test_finance_quickstart.py \
  tests/seocho/test_structured_engine_wiring.py \
  tests/seocho/test_repair_loop.py \
  tests/seocho/test_grounded_text2cypher.py \
  tests/seocho/test_structured_organ_fixes.py \
  tests/seocho/test_prompt_prefix_stability.py \
  tests/seocho/test_run_spec.py \
  tests/seocho/test_e2e_runner.py \
  tests/seocho/test_scaffold.py \
  tests/seocho/test_ontology_enforcement.py \
  tests/seocho/test_generic_label_coercion.py \
  extraction/tests/test_indexing_contract_regression.py \
  tests/seocho/test_generic_relationship_coercion.py \
  tests/seocho/test_extraction_split_retry.py \
  tests/seocho/test_run_template.py \
  tests/seocho/test_sweep.py \
  tests/seocho/test_entity_identity.py \
  tests/seocho/test_triage_metadata.py \
  tests/seocho/test_plan_quality_explain.py \
  tests/seocho/test_import_boundaries.py \
  tests/seocho/test_ontology_package_surface.py \
  tests/seocho/test_package_completeness.py \
  tests/seocho/test_client_namespaces.py \
  tests/seocho/test_env_contract.py \
  rust/crates/seocho-llm-conformance/python/test_exchange_v1.py \
  -q

# Run the two SDK-backed modules together. If both skip at collection, pytest
# exits with no tests collected instead of hiding the gap in the main suite.
uv run pytest -q tests/seocho/test_indexing_quality_metrics.py tests/seocho/test_histogram_buckets.py

# These suites install an agents stub at import time. Keep it out of the API suite.
uv run pytest -q extraction/tests/test_agent_factory.py extraction/tests/test_debate.py

git diff --check
scripts/ci/check-runtime-shell-contract.sh
bash scripts/ci/check-module-ownership-contract.sh
python3 scripts/ci/check-import-boundaries.py
scripts/ci/check-root-hierarchy-contract.sh
python3 scripts/ci/check-env-contract.py
scripts/pm/lint-agent-docs.sh

# Keep real-world identities out of tracked content and commit metadata.
bash scripts/ci/check-identity-contract.sh
