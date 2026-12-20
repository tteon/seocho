"""Exercise the offline README example, including invalid and stale evidence."""

from dataclasses import replace
from pathlib import Path
import runpy

import pytest

demo = runpy.run_path(
    str(Path(__file__).resolve().parents[2] / "examples/agent_memory/receipt.py")
)
revision, answer = demo["revision"], demo["answer"]


def test_correction_requires_a_fresh_projection() -> None:
    first = revision(1, "Alex Kim", "directory.md")
    update = revision(2, "Jane Park", "board-note.md")
    assert update.supersedes_revision == first.revision
    assert answer(first, projected=1)[0] == "Alex Kim"
    name, waiting = answer(update, projected=1)
    assert (name, waiting.support_status) == ("withheld", "stale")
    assert not waiting.usage.evidence_refs and not waiting.usage.provenance_refs
    name, fresh = answer(update, projected=2)
    assert name == "Jane Park" and fresh.support_status == "supported"
    assert fresh.usage.provenance_refs == ("board-note.md",)
    assert fresh.usage.memory_revision_refs == ("acme-ceo:r2",)


def test_wrong_scope_and_reversed_edge_are_not_evidence() -> None:
    head = revision(1, "Alex Kim", "directory.md")
    with pytest.raises(ValueError, match="workspace"):
        answer(replace(head, workspace_id="another"), projected=1)
    with pytest.raises(ValueError, match="canonical"):
        answer(replace(head, canonical=False), projected=1)
    edge = head.payload["relationships"][0]
    for edges in ([], [edge, edge], [dict(edge, source="acme", target="leader")]):
        changed = replace(head, payload=dict(head.payload, relationships=edges))
        name, receipt = answer(changed, projected=1)
        assert name == "withheld" and receipt.support_status == "unsupported"
        assert receipt.usage.missing_slots == ("CEO_OF",)


def test_optional_metric_example(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import MagicMock, call

    root = Path(__file__).resolve().parents[2] / "examples/auto_ontology"
    monkeypatch.syspath_prepend(str(root))
    example = runpy.run_path(str(root / "metric_demo.py"))
    ask = example["ask"]
    connect = MagicMock()
    connection = connect.return_value.__enter__.return_value
    connection.autocommit = False
    execute = connection.execute
    execute.return_value.fetchone.return_value = (200,)
    attribute = SimpleNamespace(
        id="revenue",
        term_id="orders",
        certified=True,
        review_status="current",
        expression="SUM(amount)",
    )
    result = ask(connect, attribute)
    assert (result.status, result.value) == ("supported", "200")
    assert result.receipt.usage.provenance_refs == ("catalog", "sales")
    connect.assert_called_once_with(example["READER"])
    assert execute.call_args_list == [
        call("SET TRANSACTION READ ONLY"),
        call("SET LOCAL statement_timeout = '5s'"),
        call(
            'SELECT SUM("amount") FROM public."demo_sales" '
            'WHERE workspace_id=%s AND "buyer"=%s HAVING COUNT(*) > 0',
            ("demo", "Acme"),
        ),
    ]
    execute.return_value.fetchone.return_value = None
    assert ask(connect, attribute).status == "unsupported"
    connect.reset_mock()
    for changes in (
        {"certified": False},
        {"review_status": "pending"},
        {"term_id": "other"},
        {"expression": None},
        {"expression": "SUM(amount) + 1"},
    ):
        bad = SimpleNamespace(**(vars(attribute) | changes))
        assert ask(connect, bad).status == "unsupported"
    connect.assert_not_called()

    connection.autocommit = True
    assert ask(connect, attribute).status == "unsupported"
    execute.assert_not_called()
