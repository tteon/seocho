"""Request-local controls for unverified SQL. The host owns authorization and execution."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from typing import Literal, TypeVar

from seocho.memory.agent import Scope
from seocho.memory.agent.types import text

from .role_sql import Clarify
from .tool_routing import next_action

Key = TypeVar("Key", str, int)


def select_evidence(
    ranked: tuple[Key, ...],
    visible: frozenset[Key],
    *,
    limit: int = 6,
    dependencies: Callable[[Key], Iterable[Key]] | None = None,
) -> tuple[Key, ...]:
    """Keep three anchors, optionally insert authorized direct dependencies.

    The host supplies an ordered bounded ranking and a request-scoped reader.
    Passing no reader selects lexical retrieval. No hidden or newly inserted
    ID is ever expanded. A reader exception propagates to the host.
    """
    if type(limit) is not int or not 0 <= limit <= 6:
        raise Clarify("invalid evidence limit")
    if (
        len(ranked) > 6
        or any(type(k) not in (str, int) for k in ranked)
        or len(set(ranked)) != len(ranked)
        or not visible.issuperset(ranked)
    ):
        raise Clarify("expected distinct visible evidence")
    if limit <= 3 or dependencies is None:
        return ranked[:limit]
    selected = list(ranked[:3])
    for root in ranked[:3]:
        for key in islice(dependencies(root), 5):
            if type(key) in (str, int) and key in visible and key not in selected:
                selected.append(key)
                if len(selected) == limit:
                    return tuple(selected)
    return tuple(dict.fromkeys(selected + list(ranked)))[:limit]


@dataclass(frozen=True)
class Turn:
    """Reconstruct this identity from authenticated host state on each operation."""

    scope: Scope
    request: str
    phase: str
    dataset: str
    catalog: str
    policy: str

    def __post_init__(self) -> None:
        for item in (self.request, self.phase, self.dataset, self.catalog, self.policy):
            text(item)


class PendingSQL:
    """One volatile slot per serialized turn, never a reviewed memory or SQL executor.

    Only the host can confirm a resolution after checking its source and meaning.
    Asking a question and receiving a tool response do not change this state.
    Close on cancellation, expiry or a phase change. Do not serialize the slot.
    """

    def __init__(self, turn: Turn, issues: tuple[str, ...]) -> None:
        if len(issues) > 32 or len(set(issues)) != len(issues):
            raise Clarify("invalid unresolved issues")
        self._turn = turn
        self._open = {text(k) for k in issues}
        self._resolved: dict[str, str] = {}
        self._draft: str | None = None
        self._closed = False

    def _check(self, turn: Turn) -> None:
        if self._closed or turn != self._turn:
            raise Clarify("inactive or stale turn")

    def __getstate__(self) -> None:
        raise TypeError("pending SQL is local to the current request")

    def resolutions(self, turn: Turn) -> tuple[tuple[str, str], ...]:
        """Read host confirmation references before consuming the slot."""
        self._check(turn)
        return tuple(self._resolved.items())

    def remaining(self, turn: Turn) -> frozenset[str]:
        self._check(turn)
        return frozenset(self._open)

    def hold(self, turn: Turn, sql: str) -> None:
        """Replace only on a deliberate host decision. Never execute this value."""
        self._check(turn)
        if type(sql) is not str or not sql.strip() or len(sql) > 16384 or "\x00" in sql:
            raise Clarify("invalid draft")
        self._draft = sql

    def confirm(
        self, turn: Turn, issue: str, *, evidence_ref: str, preserves_draft: bool
    ) -> None:
        self._check(turn)
        if issue not in self._open or type(preserves_draft) is not bool:
            raise Clarify("unexpected resolution")
        self._resolved[issue] = text(evidence_ref)
        self._open.remove(issue)
        if not preserves_draft:
            self._draft = None

    def action(
        self,
        turn: Turn,
        *,
        turns_left: int,
        tools_left: int,
        can_ask: bool,
        can_submit: bool,
    ) -> Literal["ask_user", "submit", "auto", "stop"]:
        self._check(turn)
        if (
            any(type(n) is not int for n in (turns_left, tools_left))
            or type(can_ask) is not bool
            or type(can_submit) is not bool
        ):
            raise Clarify("invalid tool availability")
        return next_action(
            turns_left=turns_left,
            tools_left=tools_left,
            can_ask=can_ask,
            can_submit=can_submit,
            needs_clarification=bool(self._open),
            has_draft=self._draft is not None,
        )

    def take_for_validation(
        self, turn: Turn, *, turns_left: int, tools_left: int, can_submit: bool
    ) -> str:
        self._check(turn)
        if (
            self._open
            or self._draft is None
            or can_submit is not True
            or any(type(x) is not int or x <= 0 for x in (turns_left, tools_left))
        ):
            raise Clarify("draft unavailable")
        result = self._draft
        self.close()
        return result

    def close(self) -> None:
        self._closed = True
        self._draft = None
        self._open.clear()
        self._resolved.clear()


def submission_window(
    *,
    turns_left: int,
    tools_left: int,
    can_submit: bool,
    blocked: bool,
    needs_clarification: bool,
) -> Literal["continue", "offer_submit", "stop"]:
    """Advise on the host's discretionary wait at the final opportunity only.

    Count the current decision in both budgets. Earlier decisions stay under
    normal host control. Offering a tool never authorizes or executes SQL.
    """
    if min(turns_left, tools_left) > 1:
        return "continue"
    action = next_action(
        turns_left=turns_left,
        tools_left=tools_left,
        can_ask=False,
        can_submit=can_submit,
        needs_clarification=blocked or needs_clarification,
        has_draft=False,
    )
    return "offer_submit" if action == "submit" else "stop"
