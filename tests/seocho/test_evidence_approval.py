from dataclasses import replace
from itertools import product
from pathlib import Path

import pytest

from seocho.memory.agent import EvidenceApproval


@pytest.fixture(autouse=True)
def example_imports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))


@pytest.fixture
def approval() -> EvidenceApproval:
    from examples.agent_memory.revocation import WITNESSES, answer, initial

    return EvidenceApproval(answer(), initial(), WITNESSES)


def test_only_complete_original_paths_survive(approval: EvidenceApproval) -> None:
    from examples.agent_memory.revocation import FACTS, initial

    for bits in product((False, True), repeat=4):
        facts = frozenset(f for f, b in zip(FACTS, bits, strict=True) if b)
        expected = (bits[0] and bits[1]) or (bits[2] and bits[3])
        assert approval.allows(replace(initial(), facts=facts)) == expected
    new = replace(initial(), facts=frozenset({"other"}))
    assert not approval.allows(new)
    assert EvidenceApproval(approval.answer, new, (new.facts,)).allows(new)


def test_scope_is_not_transferable(approval: EvidenceApproval) -> None:
    from examples.agent_memory.revocation import initial

    state = initial()
    for field in ("workspace_id", "subject", "session_id", "agent_id"):
        assert not approval.allows(
            replace(state, scope=replace(state.scope, **{field: "other"}))
        )
    for change in (
        {"enabled": False},
        {"grant_id": "new"},
        {"value": "SOUTH"},
        {"value": None},
        {"conflict": True},
        {"action": "read"},
        {"resource_id": "other"},
    ):
        assert not approval.allows(replace(state, **change))


def test_incomplete_or_malformed_witnesses_cannot_be_preapproved() -> None:
    from examples.agent_memory.revocation import WITNESSES, answer, initial

    proposal = answer()
    for paths in (
        (),
        (frozenset(),),
        (*WITNESSES, frozenset({"future"})),
        (frozenset({""}),),
    ):
        with pytest.raises(ValueError):
            EvidenceApproval(proposal, initial(), paths)
    with pytest.raises(TypeError):
        EvidenceApproval(proposal, initial(), ({"mutable"},))
    with pytest.raises(TypeError):
        replace(initial(), facts=set(initial().facts))
    with pytest.raises(TypeError):
        replace(initial(), enabled=1)


def test_approval_requires_supported_answer_and_matching_receipt() -> None:
    from examples.agent_memory.revocation import WITNESSES, answer, initial

    a = answer()
    assert a.receipt is not None
    for bad in (
        replace(a, status="stale"),
        replace(a, value="SOUTH"),
        replace(a, receipt=None),
        replace(a, receipt=replace(a.receipt, support_status="partial")),
    ):
        with pytest.raises(ValueError):
            EvidenceApproval(bad, initial(), WITNESSES)
    for state in (
        replace(initial(), enabled=False),
        replace(initial(), conflict=True),
        replace(initial(), scope=replace(initial().scope, workspace_id="another")),
        replace(initial(), scope=replace(initial().scope, session_id="new")),
    ):
        with pytest.raises(ValueError):
            EvidenceApproval(a, state, WITNESSES)


def test_only_installed_changes_affect_the_tool() -> None:
    from examples.agent_memory.revocation.replay import replay

    rows = {(r["case"], r["arm"]): r for r in replay()["rows"]}
    assert len(rows) == 26 * 4
    for (case, arm), row in rows.items():
        if arm == "PROOF" and not case.startswith("lag_"):
            assert row["actual"] == row["expected"]
    assert rows["mask_0011", "REV"]["actual"] == []
    assert rows["fresh_pair", "VALUE"]["actual"] == ["old", "new"]
    assert rows["fresh_pair", "PROOF"]["actual"] == ["new"]
    fresh = rows["fresh_pair", "PROOF"]["events"]
    assert [(e["job"], e["result"]) for e in fresh if e["event"] == "/deliver"] == [
        ("old", "orphan"),
        ("new", "applied"),
    ]
    assert rows["lag_evidence", "PROOF"]["actual"] == ["old"]
    assert rows["lag_grant", "PROOF"]["actual"] == ["old"]
    assert rows["restart_old", "PROOF"]["actual"] == []
    events = rows["lost_reply", "PROOF"]["events"]
    assert [e["result"] for e in events if e["event"] in ("/lookup", "/deliver")] == [
        "unknown",
        "prior",
        "prior",
    ]
    assert rows["race", "PROOF"]["actual"] == ["old"]
