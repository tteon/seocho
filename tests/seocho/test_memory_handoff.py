"""Host-side controls around an untrusted model callback."""

from dataclasses import replace
from functools import partial
from pathlib import Path
from types import ModuleType
from unittest.mock import Mock

import pytest


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2]))
    from examples.agent_memory import handoff

    return handoff


@pytest.mark.parametrize("invalid", [None, "", " ", "not-a-receipt"])
def test_invalid_handoff_never_falls_back(
    demo: ModuleType, invalid: str | None
) -> None:
    _, reader, _ = demo.example()
    model = Mock()
    assert (
        demo.relay(
            reader, demo.recipient, demo.Q, invalid, model, demo.allow_local_echo
        )
        is None
    )
    model.assert_not_called()


def test_only_the_current_authorized_value_reaches_the_model(demo: ModuleType) -> None:
    _, reader, receipt = demo.example()
    model = Mock(return_value="Alex")
    relay = partial(demo.relay, reader, question=demo.Q, reference=receipt, model=model)
    for scope in (
        replace(demo.recipient, workspace_id="other"),
        replace(demo.recipient, subject="stranger"),
    ):
        assert relay(scope, permit=demo.allow_local_echo) is None
    assert relay(demo.recipient, permit=lambda *_: False) is None
    model.assert_not_called()
    result = relay(demo.recipient, permit=demo.allow_local_echo)
    assert result and result.value == "Alex" and result.receipt
    assert result.receipt.answer_id != receipt
    assert result.receipt.session_id == demo.recipient.session_id
    model.assert_called_once_with("Alex")
    model.return_value = "some other name"
    assert relay(demo.recipient, permit=demo.allow_local_echo) is None


@pytest.mark.parametrize("value", ["Alex", "Jane"])
def test_revision_changes_while_model_is_running(demo: ModuleType, value: str) -> None:
    writer, reader, receipt = demo.example()

    def during_call(name: str) -> str:
        writer.remember(
            demo.ALICE,
            "CEO_OF",
            "target",
            "Acme",
            value,
            source="directory",
            span="row 2",
            request_id="revision",
            replaces=(1,),
            valid_from=demo.JAN,
        )
        writer.sync("alpha")
        return name

    assert (
        demo.relay(
            reader, demo.recipient, demo.Q, receipt, during_call, demo.allow_local_echo
        )
        is None
    )
    assert reader.ask(demo.recipient, demo.Q).value == value
    model = Mock()
    assert (
        demo.relay(
            reader, demo.recipient, demo.Q, receipt, model, demo.allow_local_echo
        )
        is None
    )
    model.assert_not_called()


def test_access_revoked_during_generation_withholds_the_result(
    demo: ModuleType,
) -> None:
    _, reader, receipt = demo.example()
    grant = reader.access(demo.recipient)

    def revoke(name: str) -> str:
        reader.access = lambda _: replace(grant, sources=frozenset())
        return name

    assert (
        demo.relay(
            reader, demo.recipient, demo.Q, receipt, revoke, demo.allow_local_echo
        )
        is None
    )
    model = Mock()
    assert (
        demo.relay(
            reader, demo.recipient, demo.Q, receipt, model, demo.allow_local_echo
        )
        is None
    )
    model.assert_not_called()


def test_model_timeout_cannot_return_a_cached_name(demo: ModuleType) -> None:
    _, reader, receipt = demo.example()
    model = Mock(side_effect=TimeoutError)
    with pytest.raises(TimeoutError):
        demo.relay(
            reader, demo.recipient, demo.Q, receipt, model, demo.allow_local_echo
        )
    model.assert_called_once_with("Alex")


def test_unrelated_evidence_cannot_authorize_an_identical_answer(
    demo: ModuleType,
) -> None:
    writer, reader, receipt = demo.example()
    writer.remember(
        demo.ALICE,
        "CEO_OF",
        "target",
        "Beta",
        "Alex",
        source="directory",
        span="row 2",
        request_id="beta",
        valid_from=demo.JAN,
    )
    writer.sync("alpha")
    question = "Who leads Beta?"
    assert reader.ask(demo.recipient, question).value == "Alex"
    model = Mock(return_value="Alex")
    permit = Mock(return_value=True)
    assert demo.relay(reader, demo.recipient, question, receipt, model, permit) is None
    model.assert_not_called()
    permit.assert_not_called()
