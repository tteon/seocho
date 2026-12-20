"""Opt-in, per-episode table visibility diagnostics for offline evaluation.

Only qualified table identities enter the trace. Keep labels on the scoring
side, outside retrieval and model prompts. No global state or I/O.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from itertools import chain
from typing import Literal, NamedTuple


class Episode(NamedTuple):
    workspace: str
    run: str
    case: str
    arm: str
    repeat: int


class Table(NamedTuple):
    database: str
    schema: str
    name: str


@dataclass(frozen=True)
class Retrieval:
    episode: Episode
    ordinal: int
    shown: frozenset[Table]
    full: frozenset[Table]
    candidates: tuple[Table, ...] | None = None


def _qualified(table: Table) -> bool:
    return all(isinstance(part, str) and part.strip() for part in table)


def capture_catalog(
    episode: Episode,
    ordinal: int,
    *,
    database: str | None,
    shown: Collection[tuple[str, str]],
    seen: Collection[Mapping[str, object]],
    candidates: Sequence[Table] | None = None,
) -> Retrieval | None:
    """Copy one single-database Auto Ontology view after a retrieve call.

    Follow the host's lowercase (schema, name) convention. Omit candidates
    when the ranked input wasn't captured. An overflow note alone does not
    make a table visible. Missing or conflicting scope is unscorable.
    """
    if not database or not database.strip():
        return None
    visible = frozenset(Table(database, schema, name) for schema, name in shown)
    ranked = None if candidates is None else tuple(candidates)
    if any(
        t.database != database or not _qualified(t)
        for t in chain(visible, ranked or ())
    ):
        return None
    blocks = set()
    for item in seen:
        schema, name = item.get("schema_name"), item.get("name")
        if (
            item.get("database_name") != database
            or not isinstance(schema, str)
            or not isinstance(name, str)
        ):
            return None
        blocks.add(Table(database, schema.lower(), name.lower()))
    if not blocks <= visible:
        return None
    return Retrieval(episode, ordinal, visible, frozenset(blocks), ranked)


@dataclass(frozen=True)
class Coverage:
    status: Literal[
        "unknown",
        "unlabeled",
        "no_retrieval",
        "outside_candidates",
        "not_shown",
        "shown_only",
        "full",
    ]
    first_shown: int | None = None
    first_full: int | None = None


def coverage(
    episode: Episode,
    turns: Sequence[Retrieval | None],
    *,
    expected_calls: int | None,
    accepted: Sequence[frozenset[Table]],
) -> Coverage:
    """Score cumulative observations against independent acceptable table sets.

    Get expected_calls from the tool log so a missing tail cannot look like
    a shorter successful run. An empty candidate list is a known empty search.
    """
    if not accepted:
        return Coverage("unlabeled")
    if any(not group or not all(map(_qualified, group)) for group in accepted):
        raise ValueError("Each alternative needs a nonempty set of qualified tables")
    if not all(
        field.strip()
        for field in (episode.workspace, episode.run, episode.case, episode.arm)
    ):
        return Coverage("unknown")
    if expected_calls != len(turns):
        return Coverage("unknown")
    if not turns:
        return Coverage("no_retrieval")

    shown: frozenset[Table] = frozenset()
    full: frozenset[Table] = frozenset()
    offered: set[Table] = set()
    ranked_complete = True
    first_shown = first_full = None
    for number, turn in enumerate(turns, 1):
        if turn is None or turn.episode != episode or turn.ordinal != number:
            return Coverage("unknown")
        if not (shown <= turn.shown and full <= turn.full <= turn.shown):
            return Coverage("unknown")
        shown, full = turn.shown, turn.full
        if turn.candidates is None:
            ranked_complete = False
        else:
            offered.update(turn.candidates)
        if first_shown is None and any(group <= shown for group in accepted):
            first_shown = number
        if first_full is None and any(group <= full for group in accepted):
            first_full = number

    if first_full is not None:
        return Coverage("full", first_shown, first_full)
    if first_shown is not None:
        return Coverage("shown_only", first_shown)
    offered.update(shown)
    if ranked_complete and not any(group <= offered for group in accepted):
        return Coverage("outside_candidates")
    return Coverage("not_shown")
