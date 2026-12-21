import fs from 'fs';
import path from 'path';
import { execSync } from 'child_process';

const SITE_DIR = process.cwd();
const REPO_ROOT = path.resolve(SITE_DIR, '..');
const TARGET_DOCS_DIR = path.join(SITE_DIR, 'src', 'content', 'docs', 'docs');
const TARGET_BLOG_DIR = path.join(SITE_DIR, 'src', 'content', 'docs', 'blog');
const SOURCE_BLOB_BASE = 'https://github.com/tteon/seocho/blob/main/';
const SOURCE_TREE_BASE = 'https://github.com/tteon/seocho/tree/main/';

function sourceDateFor(relPath) {
  try {
    const output = execSync(
      `git -C "${REPO_ROOT}" log -1 --format=%cs -- "${relPath}"`,
      { stdio: ['ignore', 'pipe', 'ignore'] }
    ).toString().trim();
    return output || new Date().toISOString().split('T')[0];
  } catch {
    return new Date().toISOString().split('T')[0];
  }
}

const fileMappings = [
  {
    src: 'docs/WHY_SEOCHO.md',
    dest: 'why_seocho.md',
    frontmatter:
      '---\n' +
      'title: Why SEOCHO\n' +
      'description: Why SEOCHO is ontology-first and graph-native instead of generic memory-first.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/WHY_SEOCHO.md`*\n\n',
  },
  {
    src: 'docs/README.md',
    dest: '../docs.md',
    frontmatter:
      '---\n' +
      'title: Docs Home\n' +
      'description: Central Documentation Index for SEOCHO\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/README.md`*\n\n',
  },
  {
    src: 'QUICKSTART.md',
    dest: 'quickstart.md',
    frontmatter:
      '---\n' +
      'title: Quickstart\n' +
      'description: Get SEOCHO up and running in 5 minutes.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/QUICKSTART.md`*\n\n',
  },
  {
    src: 'docs/RUNTIME_DEPLOYMENT.md',
    dest: 'runtime_deployment.md',
    frontmatter:
      '---\n' +
      'title: Runtime Deployment\n' +
      'description: Full local runtime deployment guide for the Docker stack, services, and environment setup.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/RUNTIME_DEPLOYMENT.md`*\n\n',
  },
  {
    src: 'docs/APPLY_YOUR_DATA.md',
    dest: 'apply_your_data.md',
    frontmatter:
      '---\n' +
      'title: Bring Your Data\n' +
      'description: How to load your own records into SEOCHO and query them safely.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/APPLY_YOUR_DATA.md`*\n\n',
  },
  {
    src: 'docs/CONNECTORS.md',
    dest: 'connectors.md',
    frontmatter:
      '---\n' +
      'title: Connectors\n' +
      'description: Materialize Notion, Slack, DataHub, PostgreSQL, Neo4j, LangChain, and LlamaIndex data into SEOCHO runs.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/CONNECTORS.md`*\n\n',
  },
  {
    src: 'docs/PYTHON_INTERFACE_QUICKSTART.md',
    dest: 'python_sdk.md',
    frontmatter:
      '---\n' +
      'title: Python SDK\n' +
      'description: Developer-first guide to ingest data and query SEOCHO through the Python SDK.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/PYTHON_INTERFACE_QUICKSTART.md`*\n\n',
  },
  {
    src: 'docs/ONTOLOGY_MODULES.md',
    dest: 'ontology_modules.md',
    frontmatter:
      '---\n' +
      'title: Ontology modules\n' +
      'description: Compose a draft from selected vocabulary terms and review its connections.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/ONTOLOGY_MODULES.md`*\n\n',
  },
  {
    src: 'docs/FILES_AND_ARTIFACTS.md',
    dest: 'files_and_artifacts.md',
    frontmatter:
      '---\n' +
      'title: Files and Artifacts\n' +
      'description: Where ontology files, graph state, rule profiles, semantic artifacts, and traces live.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/FILES_AND_ARTIFACTS.md`*\n\n',
  },
  {
    src: 'docs/RUN_SPECS.md',
    dest: 'run_specs.md',
    frontmatter:
      '---\n' +
      'title: Run Specs\n' +
      'description: Declare ontology, documents, questions, models, and sweeps in YAML.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/RUN_SPECS.md`*\n\n',
  },
  {
    src: 'docs/AGENT_MEMORY.md',
    dest: 'agent_memory.md',
    frontmatter:
      '---\n' +
      'title: Agent Memory and Evidence\n' +
      'description: Follow a corrected fact through a graph update and inspect the evidence an agent can use.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/AGENT_MEMORY.md`*\n\n',
  },
  {
    src: 'docs/ARCHITECTURE.md',
    dest: 'architecture.md',
    frontmatter:
      '---\n' +
      'title: Architecture Overview\n' +
      'description: Public architecture overview for SEOCHO runtime, query, and evidence boundaries.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/ARCHITECTURE.md`*\n\n',
  },
  {
    src: 'docs/RUNTIME_ARCHITECTURE.md',
    dest: 'runtime_architecture.md',
    frontmatter:
      '---\n' +
      'title: Runtime Architecture\n' +
      'description: Runtime shell, service composition, local stack, and API boundary.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/RUNTIME_ARCHITECTURE.md`*\n\n',
  },
  {
    src: 'docs/QUERY_ARCHITECTURE.md',
    dest: 'query_architecture.md',
    frontmatter:
      '---\n' +
      'title: Query Architecture\n' +
      'description: How SEOCHO turns user questions into graph evidence and supported answers.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/QUERY_ARCHITECTURE.md`*\n\n',
  },
  {
    src: 'docs/MAINTAINER_ARCHITECTURE_NOTES.md',
    dest: 'maintainer_architecture_notes.md',
    frontmatter:
      '---\n' +
      'title: Maintainer Architecture Notes\n' +
      'description: Migration notes, ownership boundaries, and maintainer validation guidance.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/MAINTAINER_ARCHITECTURE_NOTES.md`*\n\n',
  },
  {
    src: 'docs/WORKFLOW.md',
    dest: 'workflow.md',
    frontmatter:
      '---\n' +
      'title: Workflow\n' +
      'description: End-to-end Operational Workflow.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/WORKFLOW.md`*\n\n',
  },
  {
    src: 'docs/TUTORIAL_FIRST_RUN.md',
    dest: 'tutorial.md',
    frontmatter:
      '---\n' +
      'title: First Run Tutorial\n' +
      'description: End-to-end tutorial to start services, verify APIs, and run agent chat.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/TUTORIAL_FIRST_RUN.md`*\n\n',
  },
  {
    src: 'docs/OPEN_SOURCE_PLAYBOOK.md',
    dest: 'open_source_playbook.md',
    frontmatter:
      '---\n' +
      'title: Open Source Playbook\n' +
      'description: Extension guide for ontology, data, agent, and runtime integration.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/OPEN_SOURCE_PLAYBOOK.md`*\n\n',
  },
  {
    src: 'docs/RELEASE_AND_COMMUNITY_OPERATIONS.md',
    dest: 'release_and_community_operations.md',
    frontmatter:
      '---\n' +
      'title: Release And Community Operations\n' +
      'description: Release gates, Discord update policy, and open-source community operating rules.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/RELEASE_AND_COMMUNITY_OPERATIONS.md`*\n\n',
  },
  {
    src: 'docs/PHILOSOPHY.md',
    dest: 'philosophy.md',
    frontmatter:
      '---\n' +
      'title: Philosophy\n' +
      'description: Core Design Philosophy Charter and Operating Principles.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/PHILOSOPHY.md`*\n\n',
  },
];

const blogMappings = [
  {
    src: 'docs/PHILOSOPHY.md',
    dest: 'philosophy.md',
    frontmatter:
      '---\n' +
      'title: "SEOCHO Design Philosophy & Operating Principles"\n' +
      `date: ${sourceDateFor('docs/PHILOSOPHY.md')}\n` +
      'authors:\n' +
      '  - seocho\n' +
      'excerpt: Extract domain rules and high-value semantics from heterogeneous data into a SHACL-like semantic layer.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/PHILOSOPHY.md`*\n\n',
  },
  {
    src: 'docs/PHILOSOPHY_FEASIBILITY_REVIEW.md',
    dest: 'feasibility-review-framework.md',
    frontmatter:
      '---\n' +
      'title: "Feasibility Review Framework & Rubrics"\n' +
      `date: ${sourceDateFor('docs/PHILOSOPHY_FEASIBILITY_REVIEW.md')}\n` +
      'authors:\n' +
      '  - seocho\n' +
      'excerpt: Multi-role feasibility review framework and Go/No-Go rubric for graph data implementations.\n' +
      '---\n\n' +
      '> *Source mirrored from `seocho/docs/PHILOSOPHY_FEASIBILITY_REVIEW.md`*\n\n',
  },
];

const routeReplacements = new Map([
  ['`docs/WHY_SEOCHO.md`', '[`/docs/why_seocho/`](/docs/why_seocho/)'],
  ['`docs/README.md`', '[`/docs/`](/docs/)'],
  ['`QUICKSTART.md`', '[`/docs/quickstart/`](/docs/quickstart/)'],
  ['`docs/RUNTIME_DEPLOYMENT.md`', '[`/docs/runtime_deployment/`](/docs/runtime_deployment/)'],
  ['`docs/APPLY_YOUR_DATA.md`', '[`/docs/apply_your_data/`](/docs/apply_your_data/)'],
  ['`docs/CONNECTORS.md`', '[`/docs/connectors/`](/docs/connectors/)'],
  ['`docs/PYTHON_INTERFACE_QUICKSTART.md`', '[`/docs/python_sdk/`](/docs/python_sdk/)'],
  ['`docs/FILES_AND_ARTIFACTS.md`', '[`/docs/files_and_artifacts/`](/docs/files_and_artifacts/)'],
  ['`docs/RUN_SPECS.md`', '[`/docs/run_specs/`](/docs/run_specs/)'],
  ['`docs/ARCHITECTURE.md`', '[`/docs/architecture/`](/docs/architecture/)'],
  ['`docs/RUNTIME_ARCHITECTURE.md`', '[`/docs/runtime_architecture/`](/docs/runtime_architecture/)'],
  ['`docs/QUERY_ARCHITECTURE.md`', '[`/docs/query_architecture/`](/docs/query_architecture/)'],
  ['`docs/MAINTAINER_ARCHITECTURE_NOTES.md`', '[`/docs/maintainer_architecture_notes/`](/docs/maintainer_architecture_notes/)'],
  ['`docs/WORKFLOW.md`', '[`/docs/workflow/`](/docs/workflow/)'],
  ['`docs/TUTORIAL_FIRST_RUN.md`', '[`/docs/tutorial/`](/docs/tutorial/)'],
  ['`docs/OPEN_SOURCE_PLAYBOOK.md`', '[`/docs/open_source_playbook/`](/docs/open_source_playbook/)'],
  ['`docs/RELEASE_AND_COMMUNITY_OPERATIONS.md`', '[`/docs/release_and_community_operations/`](/docs/release_and_community_operations/)'],
  ['`docs/PHILOSOPHY.md`', '[`/docs/philosophy/`](/docs/philosophy/)'],
  ['`docs/PHILOSOPHY_FEASIBILITY_REVIEW.md`', '[`/blog/feasibility-review-framework/`](/blog/feasibility-review-framework/)'],
  ['(../README.md#execution-surfaces)', `(${SOURCE_BLOB_BASE}README.md#execution-surfaces)`],
  ['(../README.md#choose-a-mode)', `(${SOURCE_BLOB_BASE}README.md#choose-a-mode)`],
  ['(../README.md)', `(${SOURCE_BLOB_BASE}README.md)`],
  ['(README.md)', `(${SOURCE_BLOB_BASE}README.md)`],
  ['(../QUICKSTART.md)', '(/docs/quickstart/)'],
  ['(RELEASE_AND_COMMUNITY_OPERATIONS.md)', '(/docs/release_and_community_operations/)'],
  ['(RUN_SPECS.md)', '(/docs/run_specs/)'],
  ['(WHY_SEOCHO.md)', '(/docs/why_seocho/)'],
  ['(QUICKSTART.md)', '(/docs/quickstart/)'],
  ['(docs/RUNTIME_DEPLOYMENT.md)', '(/docs/runtime_deployment/)'],
  ['(RUNTIME_DEPLOYMENT.md)', '(/docs/runtime_deployment/)'],
  ['(docs/APPLY_YOUR_DATA.md)', '(/docs/apply_your_data/)'],
  ['(docs/CONNECTORS.md)', '(/docs/connectors/)'],
  [`(${SOURCE_BLOB_BASE}docs/ONTOLOGY_MODULES.md)`, '(/docs/ontology_modules/)'],
  ['(ONTOLOGY_MODULES.md)', '(/docs/ontology_modules/)'],
  ['(docs/PYTHON_INTERFACE_QUICKSTART.md)', '(/docs/python_sdk/)'],
  ['(docs/FILES_AND_ARTIFACTS.md)', '(/docs/files_and_artifacts/)'],
  ['(docs/RUN_SPECS.md)', '(/docs/run_specs/)'],
  ['(docs/RELEASE_AND_COMMUNITY_OPERATIONS.md)', '(/docs/release_and_community_operations/)'],
  ['(PYTHON_INTERFACE_QUICKSTART.md)', '(/docs/python_sdk/)'],
  ['(APPLY_YOUR_DATA.md)', '(/docs/apply_your_data/)'],
  ['(CONNECTORS.md)', '(/docs/connectors/)'],
  ['(FILES_AND_ARTIFACTS.md)', '(/docs/files_and_artifacts/)'],
  ['(ARCHITECTURE.md)', '(/docs/architecture/)'],
  ['(RUNTIME_ARCHITECTURE.md)', '(/docs/runtime_architecture/)'],
  ['(decisions/ADR-0241-agent-memory-evidence.md)', `(${SOURCE_BLOB_BASE}docs/decisions/ADR-0241-agent-memory-evidence.md)`],
  [`(${SOURCE_BLOB_BASE}docs/AGENT_MEMORY.md)`, '(/docs/agent_memory/)'],
  [`(${SOURCE_BLOB_BASE}docs/QUERY_ARCHITECTURE.md#text2cypher-in-the-local-sdk)`, '(/docs/query_architecture/#text2cypher-in-the-local-sdk)'],
  ['(SDK_CONTRACT.md)', `(${SOURCE_BLOB_BASE}docs/SDK_CONTRACT.md)`],
  ['(MEMORY_SHARING.md)', `(${SOURCE_BLOB_BASE}docs/MEMORY_SHARING.md)`],
  ['(EXPERIMENT_PLATFORM.md)', `(${SOURCE_BLOB_BASE}docs/EXPERIMENT_PLATFORM.md)`],
  ['(QUERY_ARCHITECTURE.md)', '(/docs/query_architecture/)'],
  ['(MAINTAINER_ARCHITECTURE_NOTES.md)', '(/docs/maintainer_architecture_notes/)'],
  ['(WORKFLOW.md)', '(/docs/workflow/)'],
  ['(TUTORIAL_FIRST_RUN.md)', '(/docs/tutorial/)'],
  ['(OPEN_SOURCE_PLAYBOOK.md)', '(/docs/open_source_playbook/)'],
  ['(PHILOSOPHY.md)', '(/docs/philosophy/)'],
  ['(PHILOSOPHY_FEASIBILITY_REVIEW.md)', '(/blog/feasibility-review-framework/)'],
  ['(archive/README.md)', `(${SOURCE_BLOB_BASE}docs/archive/README.md)`],
  ['(reference/README.md)', `(${SOURCE_BLOB_BASE}docs/reference/README.md)`],
  ['(maintainers/README.md)', `(${SOURCE_BLOB_BASE}docs/maintainers/README.md)`],
  ['(BENCHMARKS.md)', `(${SOURCE_BLOB_BASE}docs/BENCHMARKS.md)`],
  ['(AGENT_DESIGN_SPECS.md)', `(${SOURCE_BLOB_BASE}docs/AGENT_DESIGN_SPECS.md)`],
  ['(INDEXING_DESIGN_SPECS.md)', `(${SOURCE_BLOB_BASE}docs/INDEXING_DESIGN_SPECS.md)`],
  ['(BEGINNER_GUIDE.md)', `(${SOURCE_BLOB_BASE}docs/BEGINNER_GUIDE.md)`],
  ['(BEGINNER_PIPELINES_DEMO.md)', `(${SOURCE_BLOB_BASE}docs/BEGINNER_PIPELINES_DEMO.md)`],
  ['(REPOSITORY_LAYOUT.md)', `(${SOURCE_BLOB_BASE}docs/REPOSITORY_LAYOUT.md)`],
  ['(GITHUB_AUTOMATION.md)', `(${SOURCE_BLOB_BASE}docs/GITHUB_AUTOMATION.md)`],
  ['(ARCHITECTURE_HEALTH.md)', `(${SOURCE_BLOB_BASE}docs/ARCHITECTURE_HEALTH.md)`],
  ['(INTERNAL_CLASS_DESIGN.md)', `(${SOURCE_BLOB_BASE}docs/INTERNAL_CLASS_DESIGN.md)`],
  ['(MODULE_OWNERSHIP_MAP.md)', `(${SOURCE_BLOB_BASE}docs/MODULE_OWNERSHIP_MAP.md)`],
  ['(USECASES.md)', `(${SOURCE_BLOB_BASE}docs/USECASES.md)`],
  ['(presentations/SEOCHO_OVERVIEW_DEEP_DIVE.md)', `(${SOURCE_BLOB_BASE}docs/presentations/SEOCHO_OVERVIEW_DEEP_DIVE.md)`],
  ['(RUNTIME_PACKAGE_MIGRATION.md)', `(${SOURCE_BLOB_BASE}docs/RUNTIME_PACKAGE_MIGRATION.md)`],
  ['(GRAPH_RAG_AGENT_HANDOFF_SPEC.md)', `(${SOURCE_BLOB_BASE}docs/GRAPH_RAG_AGENT_HANDOFF_SPEC.md)`],
  ['(ONTOLOGY_RUN_CONTEXT_STRATEGY.md)', `(${SOURCE_BLOB_BASE}docs/ONTOLOGY_RUN_CONTEXT_STRATEGY.md)`],
  ['(PROPERTY_GRAPH_LENS_STRATEGY.md)', `(${SOURCE_BLOB_BASE}docs/PROPERTY_GRAPH_LENS_STRATEGY.md)`],
  ['(ISSUE_TASK_SYSTEM.md)', `(${SOURCE_BLOB_BASE}docs/ISSUE_TASK_SYSTEM.md)`],
  ['(REPOSITORY_HIERARCHY_REVIEW.md)', `(${SOURCE_BLOB_BASE}docs/REPOSITORY_HIERARCHY_REVIEW.md)`],
  ['(KNOWN_ISSUE.md)', `(${SOURCE_BLOB_BASE}docs/archive/KNOWN_ISSUE.md)`],
  ['(BEADS_OPERATING_MODEL.md)', `(${SOURCE_BLOB_BASE}docs/BEADS_OPERATING_MODEL.md)`],
  ['(decisions/DECISION_LOG.md)', `(${SOURCE_BLOB_BASE}docs/decisions/DECISION_LOG.md)`],
  ['(../CONTRIBUTING.md)', `(${SOURCE_BLOB_BASE}CONTRIBUTING.md)`],
  ['(../website/public/images/docs-core-loop.svg)', '(/images/docs-core-loop.svg)'],
  ['src="../website/public/images/docs-core-loop.svg"', 'src="/images/docs-core-loop.svg"'],
  ['(../website/public/images/docs-reader-map.svg)', '(/images/docs-reader-map.svg)'],
  ['src="../website/public/images/docs-reader-map.svg"', 'src="/images/docs-reader-map.svg"'],
  ['(../website/public/images/docs-evidence-loop.svg)', '(/images/docs-evidence-loop.svg)'],
  ['src="../website/public/images/docs-evidence-loop.svg"', 'src="/images/docs-evidence-loop.svg"'],
  ['(../examples/agent_memory/receipt.py)', `(${SOURCE_BLOB_BASE}examples/agent_memory/receipt.py)`],
  ['(../examples/agent_designs/)', `(${SOURCE_TREE_BASE}examples/agent_designs)`],
  ['(../examples/indexing_designs/)', `(${SOURCE_TREE_BASE}examples/indexing_designs)`],
  ['(../examples/agent_designs/planning_multi_agent_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/planning_multi_agent_manufacturing.yaml)`],
  ['(../examples/agent_designs/reflection_chain_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/reflection_chain_manufacturing.yaml)`],
  ['(../examples/agent_designs/memory_tool_use_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/memory_tool_use_manufacturing.yaml)`],
  ['(../examples/indexing_designs/lpg_manufacturing_provenance.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/lpg_manufacturing_provenance.yaml)`],
  ['(../examples/indexing_designs/rdf_deductive_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/rdf_deductive_manufacturing.yaml)`],
  ['(../examples/indexing_designs/hybrid_inquiry_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/hybrid_inquiry_manufacturing.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/agent_designs)', `(${SOURCE_TREE_BASE}examples/agent_designs)`],
  ['(/tmp/seocho-land-finder-e2e/examples/indexing_designs)', `(${SOURCE_TREE_BASE}examples/indexing_designs)`],
  ['(/tmp/seocho-land-finder-e2e/examples/agent_designs/planning_multi_agent_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/planning_multi_agent_manufacturing.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/agent_designs/reflection_chain_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/reflection_chain_manufacturing.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/agent_designs/memory_tool_use_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/agent_designs/memory_tool_use_manufacturing.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/indexing_designs/lpg_manufacturing_provenance.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/lpg_manufacturing_provenance.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/indexing_designs/rdf_deductive_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/rdf_deductive_manufacturing.yaml)`],
  ['(/tmp/seocho-land-finder-e2e/examples/indexing_designs/hybrid_inquiry_manufacturing.yaml)', `(${SOURCE_BLOB_BASE}examples/indexing_designs/hybrid_inquiry_manufacturing.yaml)`],
]);

function rewriteWebsiteRoutes(content) {
  let rewritten = content;
  for (const [sourceRef, routeLink] of routeReplacements.entries()) {
    rewritten = rewritten.replaceAll(sourceRef, routeLink);
  }
  return rewritten;
}

function renderMirroredContent(mapping) {
  const sourcePath = path.join(REPO_ROOT, mapping.src);
  if (!fs.existsSync(sourcePath)) {
    throw new Error(`Missing source file in repo: ${mapping.src}`);
  }

  let content = fs.readFileSync(sourcePath, 'utf8');
  content = content.replace(/^#\s(.*?)\n/m, '');
  content = rewriteWebsiteRoutes(content);
  return mapping.frontmatter + content;
}

function cleanGeneratedOutputs() {
  fs.rmSync(TARGET_DOCS_DIR, { recursive: true, force: true });
  fs.rmSync(path.join(SITE_DIR, 'src', 'content', 'docs', 'docs.md'), { force: true });
  fs.rmSync(path.join(TARGET_BLOG_DIR, 'philosophy.md'), { force: true });
  fs.rmSync(path.join(TARGET_BLOG_DIR, 'feasibility-review-framework.md'), { force: true });
  fs.mkdirSync(TARGET_DOCS_DIR, { recursive: true });
  fs.mkdirSync(TARGET_BLOG_DIR, { recursive: true });
}

function writeMappings(mappings, targetDir) {
  for (const mapping of mappings) {
    const rendered = renderMirroredContent(mapping);
    const destPath = path.join(targetDir, mapping.dest);
    fs.writeFileSync(destPath, rendered);
    console.log(`Generated ${mapping.src} -> ${path.relative(SITE_DIR, destPath)}`);
  }
}

cleanGeneratedOutputs();
writeMappings(fileMappings, TARGET_DOCS_DIR);
writeMappings(blogMappings, TARGET_BLOG_DIR);
console.log('Mirrored docs generated from repo-root source docs.');
