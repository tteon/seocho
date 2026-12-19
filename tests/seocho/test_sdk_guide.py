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


@pytest.mark.parametrize("guide", GUIDES)
def test_local_examples_bind_to_public_signature(guide):
    """A working offline demo can hide a broken first live SDK call."""
    content = (ROOT / guide).read_text(encoding="utf-8")
    signature = inspect.signature(Seocho.local)
    checked = 0
    for block in re.findall(r"^```python\n(.*?)^```", content, re.MULTILINE | re.DOTALL):
        if "Seocho.local(" not in block:
            continue
        for call in ast.walk(ast.parse(block, filename=guide)):
            if isinstance(call, ast.Call) and ast.unparse(call.func) == "Seocho.local":
                signature.bind(*call.args, **{kw.arg: kw.value for kw in call.keywords})
                checked += 1
    assert checked, f"No Seocho.local example found in {guide}"
