"""One-shot execution of the reviewed report a host confirmed during clarification."""

from dataclasses import asdict, replace
from typing import Any

from seocho.memory.agent import Access, Scope
from seocho.memory.agent.types import digest, text

from .interactive_sql import PendingSQL, Turn
from .role_sql import Clarify
from .sql_router import Budget, Confirmed, Preview, Report, Router, Usage
from .verified_sql import Dataset, Output


def confirmation_ref(turn: Turn, issue: str, preview: Preview) -> str:
    """Identify the exact choice shown for one issue. The host verifies intent separately."""
    if preview.scope != turn.scope or preview.dataset_id != turn.dataset:
        raise PermissionError("preview outside turn")
    if preview.plan.version != turn.catalog:
        raise Clarify("stale preview")
    return digest("reviewed-turn-v1", asdict(turn), text(issue), asdict(preview))


def run_reviewed_turn(
    pending: PendingSQL,
    turn: Turn,
    router: Router,
    db: Any,
    data: Dataset,
    expected: Output,
    *,
    confirmed: Confirmed,
    issues: tuple[str, ...],
    turns_left: int,
    tools_left: int,
    can_submit: bool,
    required_filters: tuple[str, ...] = (),
    budget: Budget = Budget(memory_reads=3),
    usage: Usage | None = None,
) -> Report:
    """Consume a fully resolved serialized turn and recompile in a fresh read snapshot.

    Use the original host issue list, a private preview and an independent
    request plan. Never run the held draft, even if the reviewed route fails.
    """
    if pending.remaining(turn):
        raise Clarify("unresolved report questions")
    if can_submit is not True or any(
        type(n) is not int or n <= 0 for n in (turns_left, tools_left)
    ):
        raise Clarify("submission unavailable")
    resolutions = dict(pending.resolutions(turn))
    if (
        not issues
        or len(issues) != len(resolutions)
        or set(issues) != resolutions.keys()
    ):
        raise Clarify("expected the original report questions")
    # Consume before any external callback, including policy and memory reads.
    pending.close()
    if turn.dataset != data.dataset_id or turn.scope.workspace_id != data.workspace_id:
        raise PermissionError("dataset outside turn")
    if turn.catalog != data.catalog.version or any(
        resolutions[issue] != confirmation_ref(turn, issue, confirmed.preview)
        for issue in issues
    ):
        raise Clarify("report selection changed")

    def current_policy(scope: Scope) -> Access:
        grant = router.policy(scope)
        if grant.version != turn.policy:
            raise PermissionError("turn policy changed")
        return grant

    return replace(router, policy=current_policy).run(
        turn.scope,
        db,
        data,
        expected,
        confirmed=confirmed,
        required_filters=required_filters,
        budget=budget,
        usage=usage,
    )
