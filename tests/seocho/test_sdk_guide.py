"""Check documented local constructors without running user-facing snippets."""

import ast
import inspect
import re
from pathlib import Path

import pytest

from seocho import Seocho

ROOT = Path(__file__).resolve().parents[2]
GUIDES = [
    "QUICKSTART.md",
    "docs/BEGINNER_GUIDE.md",
    "docs/PYTHON_INTERFACE_QUICKSTART.md",
    "website/src/content/docs/sdk/index.md",
    "website/src/content/docs/sdk/getting-started.md",
    "website/src/content/docs/sdk/examples.md",
]
FACTORIES = {
    "Seocho.local": Seocho.local,
    "Seocho.from_agent_design": Seocho.from_agent_design,
    "Seocho.from_indexing_design": Seocho.from_indexing_design,
}


@pytest.mark.parametrize("guide", GUIDES)
def test_local_examples_bind_to_public_signature(guide):
    """A working offline demo can hide a broken first live SDK call."""
    content = (ROOT / guide).read_text(encoding="utf-8")
    checked = set()
    for block in re.findall(r"^`{3}python\n(.*?)^`{3}", content, re.MULTILINE | re.DOTALL):
        if not any(f"{name}(" in block for name in FACTORIES):
            continue
        for call in ast.walk(ast.parse(block, filename=guide)):
            if not isinstance(call, ast.Call):
                continue
            name = ast.unparse(call.func)
            if name not in FACTORIES:
                continue
            params = {kw.arg: kw.value for kw in call.keywords}
            bound = inspect.signature(FACTORIES[name]).bind(*call.args, **params)
            # Forwarded keywords must also be valid on the actual client.
            inspect.signature(Seocho).bind_partial(**bound.arguments.get("kwargs", {}))
            assert params.keys() & {"graph", "graph_store", "base_url"}, (guide, name)
            checked.add(name)
    assert "Seocho.local" in checked, f"No Seocho.local example found in {guide}"
