import pickle
from dataclasses import replace

import pytest

from seocho.memory.agent import Scope
from seocho.semantic_layer.interactive_sql import PendingSQL, Turn, select_evidence
from seocho.semantic_layer.role_sql import Clarify

SCOPE = Scope("shop", "user", "agent", "session")
TURN = Turn(SCOPE, "req", "first", "sales", "v1", "p1")


def test_selective_evidence_keeps_anchors_and_visibility() -> None:
    ids = (1, 2, 3, 4, 5, 6)
    visible = frozenset((*ids, 7, 8, 9))
    expanded = []

    def links(k: int) -> tuple[int, ...]:
        expanded.append(k)
        return {1: (100, 2, 7, 7, 1, 9), 2: (7, 8), 3: ()}[k]

    assert select_evidence(ids, visible) == ids
    assert select_evidence(ids, visible, limit=0, dependencies=links) == ()
    assert select_evidence(ids, visible, limit=3, dependencies=links) == ids[:3]
    assert not expanded
    assert select_evidence(ids, visible, dependencies=links) == (1, 2, 3, 7, 8, 4)
    assert expanded == [1, 2, 3]
    assert select_evidence(ids, visible, dependencies=lambda _: ()) == ids
    assert select_evidence(ids, visible, limit=4, dependencies=links) == (1, 2, 3, 7)
    assert expanded[-1] == 1
    with pytest.raises(Clarify):
        select_evidence(ids, visible - {3}, dependencies=links)
    with pytest.raises(Clarify):
        select_evidence((1, 1), visible)
    with pytest.raises(Clarify):
        select_evidence(ids, visible, limit=-1)


def take(slot: PendingSQL, turn: Turn = TURN) -> str:
    return slot.take_for_validation(turn, turns_left=1, tools_left=1, can_submit=True)


def test_refusal_and_canned_reply_cannot_resolve_a_question() -> None:
    s = PendingSQL(TURN, ("role", "segment"))
    s.hold(TURN, "draft only")
    assert "draft only" not in repr(s)
    with pytest.raises(TypeError):
        pickle.dumps(s)
    with pytest.raises(Clarify):
        s.action(TURN, turns_left=True, tools_left=1, can_ask=True, can_submit=True)
    assert (
        s.action(TURN, turns_left=2, tools_left=3, can_ask=True, can_submit=True)
        == "ask_user"
    )
    # Losing the ask tool changes availability only.
    assert (
        s.action(TURN, turns_left=2, tools_left=3, can_ask=False, can_submit=True)
        == "stop"
    )
    with pytest.raises(Clarify):
        take(s)
    with pytest.raises(ValueError):
        s.confirm(TURN, "role", evidence_ref="", preserves_draft=True)
    s.confirm(TURN, "role", evidence_ref="confirmation-1", preserves_draft=True)
    assert s.remaining(TURN) == {"segment"}
    assert s.resolutions(TURN) == (("role", "confirmation-1"),)
    with pytest.raises(Clarify):
        s.confirm(TURN, "role", evidence_ref="stale", preserves_draft=True)
    with pytest.raises(Clarify):
        take(s)
    s.confirm(TURN, "segment", evidence_ref="confirmation-2", preserves_draft=True)
    assert (
        s.action(TURN, turns_left=2, tools_left=3, can_ask=False, can_submit=True)
        == "submit"
    )
    for turns, tools, can in [(0, 1, True), (1, 0, True), (1, 1, False)]:
        with pytest.raises(Clarify):
            s.take_for_validation(
                TURN, turns_left=turns, tools_left=tools, can_submit=can
            )
    assert take(s) == "draft only"
    with pytest.raises(Clarify):
        take(s)


def test_correction_invalidates_and_close_discards() -> None:
    slot = PendingSQL(TURN, ("region",))
    slot.hold(TURN, "obsolete")
    slot.confirm(TURN, "region", evidence_ref="confirmation-3", preserves_draft=False)
    with pytest.raises(Clarify):
        take(slot)
    for bad in ("  ", "x" * 16385, "\x00"):
        with pytest.raises(Clarify):
            slot.hold(TURN, bad)
    slot.hold(TURN, "revised")
    slot.close()
    with pytest.raises(Clarify):
        take(slot)
    with pytest.raises(Clarify):
        slot.hold(TURN, "again")


@pytest.mark.parametrize(
    "other",
    [
        *(replace(TURN, scope=replace(SCOPE, **{k: "other"})) for k in vars(SCOPE)),
        *(replace(TURN, **{k: "other"}) for k in vars(TURN) if k != "scope"),
    ],
)
def test_cannot_transfer_partial_state(other: Turn) -> None:
    slot = PendingSQL(TURN, ())
    slot.hold(TURN, "original")
    with pytest.raises(Clarify):
        slot.hold(other, "overwritten")
    with pytest.raises(Clarify):
        take(slot, other)
    assert take(slot) == "original"


@pytest.mark.parametrize("ranked", [(1,), (1, 2), (1, 2, 3), (1, 2, 3, 4)])
def test_short_ranking_can_use_unfilled_slots(ranked: tuple[int, ...]) -> None:
    visible = frozenset(range(1, 9))

    def links(k: int) -> tuple[int, ...]:
        return (9, 4, 4, 5, 6) if k == 1 else ()

    assert select_evidence(ranked, visible) == ranked
    assert select_evidence(ranked, visible, limit=3, dependencies=links) == ranked[:3]
    expected = (*ranked[:3], 4, 5, 6)
    assert select_evidence(ranked, visible, dependencies=links) == expected
    assert select_evidence(ranked, visible, limit=4, dependencies=links) == expected[:4]


@pytest.mark.parametrize(
    ("turns", "tools", "available", "blocked", "required", "expected"),
    [
        (2, 2, True, False, False, "continue"),
        (2, 3, False, True, True, "continue"),
        (1, 2, True, False, False, "offer_submit"),
        (2, 1, True, False, False, "offer_submit"),
        (0, 2, True, False, False, "stop"),
        (2, 0, True, False, False, "stop"),
        (1, 1, False, False, False, "stop"),
        (1, 1, True, True, False, "stop"),
        (1, 1, True, False, True, "stop"),
    ],
)
def test_last_opportunity_respects_host_gates(
    turns, tools, available, blocked, required, expected
):
    from seocho.semantic_layer.interactive_sql import submission_window

    assert (
        submission_window(
            turns_left=turns,
            tools_left=tools,
            can_submit=available,
            blocked=blocked,
            needs_clarification=required,
        )
        == expected
    )


@pytest.mark.parametrize("turns,tools", [(2, 3), (3, 2), (2, 2)])
def test_repair_slot_is_opt_in_and_cannot_resolve_intent(
    turns: int, tools: int
) -> None:
    from seocho.semantic_layer.interactive_sql import submission_window

    slot = PendingSQL(TURN, ("role",))
    state = dict(turns_left=turns, tools_left=tools, can_submit=True)
    assert slot.action(TURN, **state, can_ask=True, reserve_repair=True) == "ask_user"
    assert slot.action(TURN, **state, can_ask=False, reserve_repair=True) == "stop"
    for blocked, required in [(True, False), (False, True), (False, False)]:
        offer = submission_window(
            **state, blocked=blocked, needs_clarification=required, reserve_repair=True
        )
        assert offer == ("continue" if blocked or required else "offer_submit")
    slot.confirm(TURN, "role", evidence_ref="verified-choice", preserves_draft=False)
    assert slot.action(TURN, **state, can_ask=True) == "auto"
    assert slot.action(TURN, **state, can_ask=True, reserve_repair=True) == "submit"
    assert (
        slot.action(
            TURN, **dict(state, can_submit=False), can_ask=True, reserve_repair=True
        )
        == "auto"
    )


def test_repair_advice_never_extends_budget_or_authorizes_execution() -> None:
    from seocho.semantic_layer.interactive_sql import submission_window

    slot = PendingSQL(TURN, ())
    options = dict(can_submit=True, reserve_repair=True)
    assert [
        slot.action(TURN, turns_left=n, tools_left=4, can_ask=True, **options)
        for n in (3, 2, 1, 0)
    ] == ["auto", "submit", "submit", "stop"]
    with pytest.raises(Clarify):
        take(slot)
    for flag in (1, "false", None):
        with pytest.raises(Clarify):
            submission_window(
                turns_left=2,
                tools_left=2,
                can_submit=True,
                blocked=False,
                needs_clarification=False,
                reserve_repair=flag,
            )
