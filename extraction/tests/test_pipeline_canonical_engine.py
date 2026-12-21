from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from seocho import NodeDef, Ontology, P, RelDef

from .. import pipeline as pipeline_module
from .. import schema_manager


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class _FakeLLM:
    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.calls = []

    def complete(self, *, system, user, temperature, response_format=None):  # noqa: ANN001
        self.calls.append({"system": system, "user": user})
        return _FakeResponse(self.payloads.pop(0))


class _FakeGraphLoader:
    def __init__(self, *_args, **_kwargs):
        self.loaded = []

    def load_graph(self, graph_data, source_id, database):  # noqa: ANN001
        self.loaded.append((graph_data, source_id, database))

    def close(self):
        return None


class _FakeVectorStore:
    def __init__(self, *_args, **_kwargs):
        self.docs = []

    def add_document(self, doc_id, content):  # noqa: ANN001
        self.docs.append((doc_id, content))

    def save_index(self, _output_dir):
        return None


class _FakeDeduplicator:
    def __init__(self, *args, **kwargs):  # noqa: ANN002, ANN003
        pass

    def deduplicate(self, extracted_data):
        return extracted_data


class _FakeSchemaManager:
    def __init__(self, *_args, **_kwargs):
        self.updated = []
        self.applied = []

    def update_schema_from_records(self, records, yaml_path):  # noqa: ANN001
        self.seed = Ontology.from_yaml(yaml_path)
        self.updated.append((records, yaml_path))

    def apply_schema(self, database, yaml_path):  # noqa: ANN001
        self.applied.append((database, yaml_path))

    def close(self):
        return None


def test_extraction_pipeline_uses_canonical_engine(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    ontology = Ontology(
        name="company_memory",
        package_id="org.example.company_memory",
        nodes={"Company": NodeDef(properties={"name": P(str)})},
        relationships={"ACQUIRED": RelDef(source="Company", target="Company")},
    )
    ontology_path = tmp_path / "ontology.yaml"
    ontology.to_yaml(ontology_path)

    fake_llm = _FakeLLM(
        [
            {
                "nodes": [
                    {"id": "1", "properties": {"name": "Acme"}},
                    {"id": "2", "properties": {"name": "Beta"}},
                ],
                "relationships": [{"source": "1", "target": "2", "type": "acquired"}],
            },
            {
                "nodes": [
                    {"id": "acme", "label": "Company", "properties": {"name": "Acme"}},
                    {"id": "beta", "label": "Company", "properties": {"name": "Beta"}},
                ]
            },
        ]
    )

    monkeypatch.setattr(
        pipeline_module, "create_llm_backend", lambda **kwargs: fake_llm
    )
    monkeypatch.setattr(pipeline_module, "GraphLoader", _FakeGraphLoader)
    monkeypatch.setattr(pipeline_module, "VectorStore", _FakeVectorStore)
    monkeypatch.setattr(pipeline_module, "EntityDeduplicator", _FakeDeduplicator)
    monkeypatch.setattr(schema_manager, "SchemaManager", _FakeSchemaManager)

    cfg = SimpleNamespace(
        model="gpt-test",
        openai_api_key="test-key",
        mock_data=False,
        enable_rule_constraints=False,
        prompts=SimpleNamespace(
            system="Ontology={{ontology_name}}\nTypes={{entity_types}}",
            user="Extract {{text}}",
        ),
        linking_prompt=SimpleNamespace(
            linking="Link entities for {{category}}:\n{{entities}}"
        ),
    )
    cfg.get = lambda key, default=None: getattr(cfg, key, default)

    pipeline = pipeline_module.ExtractionPipeline(
        cfg,
        ontology_path=str(ontology_path),
        target_database="kgnormal",
    )
    pipeline.process_item(
        {"id": "doc-1", "content": "Acme acquired Beta.", "category": "general"}
    )

    assert "Ontology=company_memory" in fake_llm.calls[0]["system"]
    loaded_graph, source_id, database = pipeline.graph_loader.loaded[0]
    assert pipeline._schema_manager.seed.name == "company_memory"
    assert list(pipeline._schema_manager.seed.nodes) == ["Company"]
    assert pipeline._schema_manager.applied[0][1] != str(ontology_path)
    assert source_id == "doc-1"
    assert database == "kgnormal"
    assert loaded_graph["nodes"][0]["label"] == "Company"
    assert loaded_graph["relationships"][0]["type"] == "ACQUIRED"
    assert pipeline.vector_store.docs == [("doc-1", "Acme acquired Beta.")]


def test_staged_schema_respects_the_whole_observation_identity(tmp_path):
    ontology = Ontology(
        "measurements",
        nodes={
            "Observation": NodeDef(
                properties={
                    "name": P(str, unique=True),
                    "sensor": P(str),
                    "event": P(str, unique=True),
                    "value": P(float, index=True),
                },
                identity_keys=["name", "sensor"],
            ),
            "Station": NodeDef(properties={"code": P(str)}, identity_keys=["code"]),
        },
    )
    path = tmp_path / "schema.yaml"
    ontology.to_yaml(path)
    manager = schema_manager.SchemaManager.__new__(schema_manager.SchemaManager)
    manager.driver = MagicMock()
    session = manager.driver.session.return_value.__enter__.return_value
    records = {
        "nodes": [
            {
                "label": "Observation",
                "id": sensor,
                "properties": {"name": "Temperature", "sensor": sensor},
            }
            for sensor in ("s1", "s2")
        ]
        + [{"label": "NewLabel", "id": "n1"}]
    }
    manager.update_schema_from_records(records, path)
    manager.apply_schema("plant", path)

    statements = [call.args[0] for call in session.run.call_args_list]
    constraints = {s for s in statements if s.startswith("CREATE CONSTRAINT")}
    expected = Ontology.from_yaml(path).to_cypher_constraints()
    assert constraints == {s for s in expected if s.startswith("CREATE CONSTRAINT")}
    assert any("REQUIRE (n.name, n.sensor) IS UNIQUE" in s for s in constraints)
    assert not any("REQUIRE n.name IS UNIQUE" in s for s in constraints)
    assert any("ON (n.value)" in s for s in statements)


def test_staging_does_not_apply_partial_or_invalid_identity_keys(tmp_path):
    path = tmp_path / "schema.yaml"
    manager = schema_manager.SchemaManager.__new__(schema_manager.SchemaManager)
    manager.driver = MagicMock()
    session = manager.driver.session.return_value.__enter__.return_value
    for invalid in ("missing", "bad key", "name"):
        node = NodeDef(
            properties={"name": P(str, unique=True), "bad key": P(str)},
            identity_keys=["name", invalid],
        )
        Ontology("sample", nodes={"Reading": node}).to_yaml(path)
        with pytest.raises(ValueError, match="identity"):
            manager.apply_schema("plant", path)
        session.run.assert_not_called()
