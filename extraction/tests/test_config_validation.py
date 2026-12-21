"""Tests for config validation."""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
from unittest.mock import patch

from ..exceptions import MissingAPIKeyError


class TestValidateConfig:
    def test_missing_api_key_raises(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}, clear=False):
            from ..config import validate_config
            with pytest.raises(MissingAPIKeyError, match="OPENAI_API_KEY"):
                validate_config()

    def test_valid_config_passes(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "sk-test123"}, clear=False):
            from ..config import validate_config
            # Should not raise
            validate_config()

    def test_absent_api_key_raises(self):
        env = os.environ.copy()
        env.pop("OPENAI_API_KEY", None)
        with patch.dict(os.environ, env, clear=True):
            from ..config import validate_config
            with pytest.raises(MissingAPIKeyError):
                validate_config()


def test_finance_target_is_explicit(monkeypatch):
    from pathlib import Path
    from extraction import config

    monkeypatch.delenv("SEOCHO_GRAPH_REGISTRY_FILE", raising=False)
    for targets in (config._default_graph_targets(), config._load_graph_targets()):
        assert [target.graph_id for target in targets] == ["kgnormal"]
    registry = Path(config.__file__).parent / "conf" / "graphs" / "finance.yaml"
    monkeypatch.setenv("SEOCHO_GRAPH_REGISTRY_FILE", str(registry))
    dbs = config.DatabaseRegistry()
    assert not dbs.is_valid("kgfibo")
    graphs = config.GraphRegistry(dbs, config._load_graph_targets())
    assert set(graphs.list_graph_ids()) == {"kgfibo", "kgnormal"}
    assert dbs.is_valid("kgfibo")


def test_provision_local_graphs_only(monkeypatch, tmp_path) -> None:
    from ..config import GraphTarget, _load_graph_targets
    from ..manage_databases import provisioning_schemas

    monkeypatch.delenv("SEOCHO_GRAPH_REGISTRY_FILE", raising=False)
    assert set(provisioning_schemas(_load_graph_targets())) == {"kgnormal", "agenttraces"}
    registry = tmp_path / "targets.yaml"
    registry.write_text("graphs: [{graph_id: finance, database: equipment}]")
    monkeypatch.setenv("SEOCHO_GRAPH_REGISTRY_FILE", str(registry))
    targets = _load_graph_targets()
    assert not targets[0].ontology_id
    assert set(provisioning_schemas([*targets, GraphTarget("remote", "other", uri="bolt://other")])) == {
        "equipment", "agenttraces",
    }
