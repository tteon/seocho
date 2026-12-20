"""Optional evidence selection after one failed SQL preflight. No SQL authority."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .role_sql import Clarify

Route = Literal["stop", "lexical", "graph"]
Names = tuple[str, ...]


@dataclass(frozen=True)
class Retry:
    route: Route
    tables: Names = ()
    prompt_tokens: int = 0


def schema_retry(
    ranked: Names,
    *,
    shown: int,
    hits: int,
    failure: str,
    retries_used: int,
    extra: int,
    remaining_tokens: int,
    count_prompt: Callable[[Names], int],
    links: tuple[tuple[str, str], ...] = (),
    policy: Literal["selective", "lexical", "graph"] = "selective",
) -> Retry:
    """Select the complete next prompt's table list or stop without a model call.

    Supply the authorized, distinct ranking for ONE database snapshot in this
    request. The first 'shown' were delivered, the first 'hits' matched text.
    Use unique host IDs for homonyms. Links are verified endpoint pairs from
    the same snapshot. They affect discovery only. The host normalizes errors,
    charges actual usage and tracks retries across calls.
    """
    stop = Retry("stop")
    if (
        failure not in ("missing_column", "missing_table")
        or type(retries_used) is not int
        or retries_used != 0
        or type(remaining_tokens) is not int
        or remaining_tokens <= 0
    ):
        return stop
    if (
        policy not in ("selective", "lexical", "graph")
        or type(shown) is not int
        or not 1 <= shown <= len(ranked)
        or type(hits) is not int
        or not 0 <= hits <= len(ranked)
        or type(extra) is not int
        or not 1 <= extra <= 6
        or any(type(t) is not str or not t.strip() for t in ranked)
        or len(set(ranked)) != len(ranked)
    ):
        raise Clarify("invalid schema retry ranking or policy")
    if shown == len(ranked):
        return stop
    prefix = ranked[:shown]
    seeds = set(prefix[:4])
    tail = ranked[shown:]
    route: Route = "lexical"
    if policy == "graph" or (policy == "selective" and failure == "missing_column"):
        visible = set(ranked)
        connected: set[str] = set()
        support: dict[str, set[str]] = {}
        for a, b in links:
            if a not in visible or b not in visible:
                raise Clarify("link outside the authorized ranking")
            if a == b:
                continue
            connected.update((a, b))
            if a in seeds:
                support.setdefault(b, set()).add(a)
            if b in seeds:
                support.setdefault(a, set()).add(b)
        if policy == "graph" or (
            2 * len(connected) >= len(ranked) and len(seeds & connected) >= 2
        ):
            matched = set(ranked[:hits])

            def priority(table: str) -> int:
                n = len(support.get(table, set()))
                return -n if n >= 2 or table in matched else 0

            promoted = sorted(tail, key=priority)[:extra]
            if set(promoted) != set(tail[:extra]):
                route = "graph"
                tail = tuple(promoted)
    tables = prefix + tail[:extra]
    tokens = count_prompt(tables)
    if type(tokens) is not int or tokens <= 0:
        raise Clarify("invalid prompt count")
    return Retry(route, tables, tokens) if tokens <= remaining_tokens else stop
