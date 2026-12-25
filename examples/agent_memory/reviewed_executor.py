"""A host rechecks an executor before reading and before returning a result.

Run with python -m examples.agent_memory.reviewed_executor. The examples
use opaque synthetic IDs. The host supplies the approved report and caller,
not the model. A real host must enforce release atomically with its policy.
"""

from datetime import datetime, timedelta, timezone
from typing import Callable

from seocho.agent.exchange import AgentExchange
from seocho.agent.identity import AgentPrincipal
from seocho.agent.tool_boundary import ToolBoundaryGuard
from seocho.tracing import log_span, start_span


def deliver(
    exchange: AgentExchange,
    *,
    report_id: str,
    principal: Callable[[], AgentPrincipal],
    read: Callable[[str], object],
) -> tuple[str, object]:
    """Return only the value the current recipient may release."""

    def allowed(actor: AgentPrincipal, action: str) -> bool:
        return (
            actor.principal_id == exchange.recipient_agent_id
            and actor.authorize(
                action=action, resource=report_id, workspace_id=exchange.workspace_id
            ).allowed
        )

    with start_span("report.handoff"):
        exchange.emit_trace()
        actor = principal()
        _, receipt = ToolBoundaryGuard().authorize_input(
            principal=actor,
            workspace_id=exchange.workspace_id,
            tool_id="read_report",
            arguments={"report_id": report_id},
        )
        ok = (
            receipt.allowed
            and exchange.memory_refs == (report_id,)
            and allowed(actor, "report.read")
        )
        log_span("report.authorize", metadata={"allowed": ok})
        if not ok:
            return "blocked", None
        with start_span("report.read"):
            result = read(report_id)
        current = principal()
        release = (
            actor.policy_version == current.policy_version
            and actor.delegation_id == current.delegation_id
            and allowed(current, "report.read")
            and allowed(current, "report.release")
        )
        log_span("report.release", metadata={"allowed": release})
        if not release:
            return "withheld", None
        return "released", result


def demo_actor() -> AgentPrincipal:
    actor = AgentPrincipal(
        "editor",
        "desk",
        frozenset({"editor"}),
        frozenset({"tool.invoke", "report.read", "report.release"}),
        frozenset({"read_report", "sales"}),
        "v1",
    )
    return actor.delegate(
        principal_id="deputy",
        delegation_id="shift",
        roles=actor.roles,
        allowed_actions=actor.allowed_actions,
        allowed_resources=actor.allowed_resources,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )


if __name__ == "__main__":
    from dataclasses import replace
    from seocho.tracing import enable_tracing, disable_tracing

    enable_tracing(backend="console")
    try:
        exchange = AgentExchange(
            "transfer",
            "desk",
            "example",
            "editor",
            "deputy",
            "reviewed",
            memory_refs=("sales",),
        )
        approved = demo_actor()
        revoked = replace(approved, allowed_actions=frozenset(), policy_version="v2")
        for grants in ((approved, approved), (revoked, revoked), (approved, revoked)):
            print(
                deliver(
                    exchange,
                    report_id="sales",
                    principal=iter(grants).__next__,
                    read=lambda _: "US",
                )
            )
    finally:
        disable_tracing()
