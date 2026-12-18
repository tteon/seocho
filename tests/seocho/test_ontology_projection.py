"""Check projection ordering and the journal acknowledgment boundary."""

from typing import Any, Mapping
from unittest.mock import MagicMock

import pytest

from seocho.memory.agent import Access, DozerGraph, InMemoryJournal, OntologyAgent


def projection() -> tuple[OntologyAgent, InMemoryJournal, MagicMock]:
    driver = MagicMock()
    run = driver.session.return_value.__enter__.return_value.run
    journal = InMemoryJournal()
    agent = OntologyAgent(
        journal, DozerGraph(driver), lambda _: Access("v1", frozenset())
    )
    fact = dict(
        kind="fact",
        source="text",
        entity="A",
        value="B",
        anchor="source",
        src="Node",
        dst="Node",
        relation="NEXT",
        meaning="v1",
    )
    with journal.atomic("w"):
        journal.append("w", "a", fact, "1")
        journal.append("w", "b", dict(fact, anchor="target"), "2")
        journal.append("w", "a", dict(kind="archive", source="text"), "3")
        journal.append("w", "a", fact, "4")
        journal.append("other", "a", fact, "1")
    return agent, journal, run


def test_dozer_batches_end_at_archives() -> None:
    agent, journal, run = projection()
    assert agent.sync("w") == 4
    before, archive, after = run.call_args_list
    assert "UNWIND" in before.args[0]
    first, second = before.kwargs["rows"]
    assert [(r["ws"], r["key"], r["seq"]) for r in (first, second)] == [
        ("w", "a", 1),
        ("w", "b", 2),
    ]
    assert first["left"] == second["right"]
    assert first["right"] == second["left"]
    assert "DETACH DELETE" in archive.args[0]
    assert archive.kwargs == dict(ws="w", key="a", seq=3)
    assert after.args[1] == dict(first, seq=4)
    assert agent.sync("w") == 0
    assert len(journal.pending("other", 10)) == 1


def test_dozer_failure_does_not_ack_prefix() -> None:
    agent, journal, run = projection()
    run.return_value.consume.side_effect = [None, RuntimeError("archive failed")]
    with pytest.raises(RuntimeError, match="archive failed"):
        agent.sync("w")
    assert len(journal.pending("w", 10)) == 4
    run.return_value.consume.side_effect = None
    assert agent.sync("w", 2) == 2
    assert run.call_args == run.call_args_list[0]
    assert agent.sync("w") == 2
    assert not journal.pending("w", 10)


def test_sync_keeps_custom_apply_and_ignores_definition_only_pages() -> None:
    class CustomGraph(DozerGraph):
        def apply(self, ws: str, key: str, seq: int, data: Mapping[str, Any]) -> None:
            calls.append((ws, key, seq, data["kind"]))

    calls: list[tuple[str, str, int, str]] = []
    agent, journal, run = projection()
    agent.graph = CustomGraph(MagicMock())
    assert agent.sync("w") == 4
    assert calls == [
        ("w", "a", 1, "fact"),
        ("w", "b", 2, "fact"),
        ("w", "a", 3, "archive"),
        ("w", "a", 4, "fact"),
    ]
    run.assert_not_called()
    plain, journal, run = projection()
    journal.append("terms", "schema", dict(kind="proposal", source="schema"), "1")
    assert plain.sync("terms") == 1
    run.assert_not_called()


def test_dozer_keeps_distinct_revisions_for_one_slot() -> None:
    agent, journal, run = projection()
    assert agent.sync("w", 3) == 3
    fact = journal.pending("w", 1)[0].payload
    journal.append("w", "a", dict(fact, value="C"), "5")
    assert agent.sync("w", 2) == 2
    old, new = run.call_args.kwargs["rows"]
    assert old["key"] == new["key"] == "a"
    assert (old["seq"], new["seq"]) == (4, 5)
    assert old["left"] == new["left"]
    assert old["right"] != new["right"]


def test_dozer_instance_apply_hook_observes_every_change(monkeypatch) -> None:
    agent, _, run = projection()
    traced = MagicMock()
    monkeypatch.setattr(agent.graph, "apply", traced)
    assert agent.sync("w") == 4
    assert [call.args[:3] for call in traced.call_args_list] == [
        ("w", "a", 1),
        ("w", "b", 2),
        ("w", "a", 3),
        ("w", "a", 4),
    ]
    run.assert_not_called()
