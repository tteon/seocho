from dataclasses import replace
from datetime import datetime, timezone
import pytest
from examples.agent_memory.reviewed_executor import deliver, demo_actor
from seocho.agent.exchange import AgentExchange


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("normal", "released"),
        ("recipient", "blocked"),
        ("workspace", "blocked"),
        ("expired", "blocked"),
        ("unrelated", "blocked"),
        ("no_tool", "blocked"),
        ("revoked", "withheld"),
        ("rotated", "withheld"),
        ("no_release", "withheld"),
    ],
)
def test_reviewed_executor(mode, expected):
    actor = demo_actor()
    exchange = AgentExchange(
        "id", "desk", "case", "editor", "deputy", "reviewed", memory_refs=("sales",)
    )
    if mode == "recipient":
        exchange = replace(exchange, recipient_agent_id="other")
    if mode == "workspace":
        exchange = replace(exchange, workspace_id="other")
    if mode == "expired":
        actor = replace(actor, expires_at=datetime(2000, 1, 1, tzinfo=timezone.utc))
    if mode == "unrelated":
        exchange = replace(exchange, memory_refs=("other",))
    if mode == "no_tool":
        actor = replace(actor, allowed_actions=actor.allowed_actions - {"tool.invoke"})
    after = actor
    if mode == "revoked":
        after = replace(actor, allowed_actions=frozenset())
    if mode == "rotated":
        after = replace(actor, delegation_id="new")
    if mode == "no_release":
        after = replace(
            actor, allowed_actions=actor.allowed_actions - {"report.release"}
        )
    calls = []

    def read(key):
        calls.append(key)
        return "private"

    result = deliver(
        exchange, report_id="sales", principal=iter([actor, after]).__next__, read=read
    )
    assert result == (expected, "private" if expected == "released" else None)
    assert calls == ([] if expected == "blocked" else ["sales"])
