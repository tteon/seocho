"""A scan proves a handover under a narrow rule, never by proximity alone."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from examples.agent_memory import handover_region as h
from seocho.memory.agent import InMemoryGraph, InMemoryJournal, OntologyAgent

Q = h.QUESTION.format(entity=7)


@pytest.fixture
def shop() -> Iterator[tuple[sqlite3.Connection, OntologyAgent]]:
    with closing(sqlite3.connect(":memory:")) as db:
        h.seed(db)
        agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), h.grant)
        token = h.propose(agent)
        assert agent.ask(h.AUTHOR, Q).value is None
        vocab = agent.ontology.approve(h.STEWARD, token)
        agent.metrics = h.Handover(db, vocab.pin)
        yield db, agent


def test_scan_needs_no_original_path(
    shop: tuple[sqlite3.Connection, OntologyAgent],
) -> None:
    db, agent = shop
    assert db.execute(h.ORIGINAL, (7,)).fetchone() is None
    # An unrestricted two-hop traversal also finds the dispatch location.
    assert db.execute(
        "SELECT device_in FROM scans WHERE for_order=7 ORDER BY id"
    ).fetchall() == [(51,), (52,)]
    db.executescript(
        "DROP TABLE parcels; DROP TABLE handovers; DROP TABLE sites; DROP TABLE countries;"
    )
    answer = agent.ask(h.AUTHOR, Q)
    assert answer.value == "Region/52" and answer.receipt
    assert h.review(None, answer.value) == "INFERRED Region/52"
    assert answer.receipt.usage.evidence_refs == (
        h.RULE,
        "Order/7 <- FOR_ORDER - Scan/82 - DEVICE_IN -> Region/52",
    )
    db.execute("UPDATE scans SET device_in=53 WHERE id=82")
    assert agent.ask(h.AUTHOR, Q).value == "Region/53"
    db.execute("UPDATE scans SET revoked=1 WHERE id=82")
    assert agent.ask(h.AUTHOR, Q).value is None


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM scans WHERE id=82",
        "UPDATE scans SET mode='remote' WHERE id=82",
        "UPDATE scans SET verified=0 WHERE id=82",
        "UPDATE scans SET revoked=NULL WHERE id=82",
        "UPDATE scans SET for_order=8 WHERE id=82",
        "UPDATE scans SET device_in=99 WHERE id=82",
        "INSERT INTO scans VALUES (83,7,51,'recipient_handover','in_person',1,0)",
        "INSERT INTO scans VALUES (83,7,52,'recipient_handover','in_person',1,0)",
        "INSERT INTO scans VALUES (83,7,NULL,'recipient_handover','in_person',1,0)",
    ],
)
def test_no_unique_valid_proof(
    shop: tuple[sqlite3.Connection, OntologyAgent], change: str
) -> None:
    db, agent = shop
    db.execute(change)
    assert agent.ask(h.AUTHOR, Q).value is None


def test_cross_check_is_separate(
    shop: tuple[sqlite3.Connection, OntologyAgent],
) -> None:
    db, agent = shop
    db.execute("UPDATE handovers SET site=31")
    original = db.execute(h.ORIGINAL, (7,)).fetchone()
    assert original == (7, 11, 21, 31, 41, 52)
    assert h.ORIGINAL.count("JOIN ") == 5 and h.INFER.count("JOIN ") == 2
    assert h.review(original, agent.ask(h.AUTHOR, Q).value) == "AGREEMENT Region/52"
    db.execute("UPDATE scans SET device_in=53 WHERE id=82")
    candidate = agent.ask(h.AUTHOR, Q)
    assert candidate.value == "Region/53"
    assert h.review(original, candidate.value) == "HOLD"


def test_scope_pin_rule_and_question(
    shop: tuple[sqlite3.Connection, OntologyAgent], monkeypatch: pytest.MonkeyPatch
) -> None:
    db, agent = shop
    assert agent.ask(replace(h.AUTHOR, workspace_id="other"), Q).value is None
    assert agent.ask(h.AUTHOR, h.QUESTION.format(entity="07")).value is None
    assert agent.ask(h.AUTHOR, "Where was order 7 dispatched?").value is None
    approved = agent.metrics
    agent.metrics = h.Handover(db, "stale")
    assert agent.ask(h.AUTHOR, Q).value is None
    agent.metrics = approved
    monkeypatch.setattr(h, "INFER", h.INFER.replace("s.verified = 1", "1 = 1"))
    assert agent.ask(h.AUTHOR, Q).value is None


def test_graph(tmp_path: Path) -> None:
    output = tmp_path / "review.html"
    h.demonstrate(output)
    page = output.read_text()
    assert "Scan/82" in page and "Disagreement - HOLD" in page
