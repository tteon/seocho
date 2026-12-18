"""Run the domain example as a user would, substituting only the live client."""
import runpy
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from seocho import Seocho


@pytest.mark.parametrize("mode", ["full", "ingest", "failure"])
def test_finance_quickstart(monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    script = Path(__file__).resolve().parents[2] / "examples/finance-compliance/quickstart.py"
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.delitem(sys.modules, "ontology", raising=False)
    argv = [str(script), "--graph", "bolt://test.invalid"]
    if mode == "ingest":
        argv.append("--skip-query")
    monkeypatch.setattr(sys, "argv", argv)
    for key in ("MARA_API_KEY", "NEO4J_USER", "NEO4J_PASSWORD"):
        monkeypatch.setenv(key, "fixture-" + key)
    factory = Mock()
    monkeypatch.setattr(Seocho, "local", factory)
    client = factory.return_value
    if mode == "failure":
        client.add.side_effect = ValueError("fixture failure")
    try:
        main = runpy.run_path(str(script))["main"]
        if mode == "failure":
            with pytest.raises(ValueError, match="fixture failure"):
                main()
        else:
            assert main() == 0
            assert client.add.call_count == 6
            assert client.ask.call_count == (4 if mode == "full" else 0)
        assert factory.call_args.kwargs["neo4j_user"] == "fixture-NEO4J_USER"
        assert factory.call_args.kwargs["neo4j_password"] == "fixture-NEO4J_PASSWORD"
        client.close.assert_called_once_with()
    finally:
        sys.modules.pop("ontology", None)
