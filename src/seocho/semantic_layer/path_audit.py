"""Offline graph checks on a bounded, already authorized slice of assertions."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from .inference import _MAX_HOPS, Entity, Path, Program
from .role_sql import Clarify, Edge, Field
from .verified_sql import Value, _validate

Fact = tuple[Value, str, Value]


@dataclass(frozen=True)
class Audit:
    """A witness for testing whether two functional roles are interchangeable."""

    status: Literal["unknown", "nonfunctional", "counterexample", "agreement"]
    observed: tuple[Fact, ...]
    proposed: tuple[Fact, ...]


def _identity(entity: Entity, key: Value) -> Value:
    _validate(Field("", entity.key, (), entity.kind, ""), key)
    return entity.identity(key)


Adjacency = dict[tuple[str, Value], dict[str, set[Value]]]


def _index(program: Program, facts: Iterable[Fact]) -> Adjacency:
    adjacency: Adjacency = defaultdict(dict)
    for i, (a, role, b) in enumerate(facts):
        if i >= 4096:
            raise Clarify("graph slice budget exceeded")
        edge = program.edges.get(role)
        if not isinstance(edge, Edge) or role in program.rules:
            raise Clarify("expected an asserted edge")
        source = program.entities.get(edge.source)
        target = program.entities.get(edge.target)
        if not source or not target or target.key != edge.ref:
            raise Clarify("unknown edge endpoint")
        a, b = _identity(source, a), _identity(target, b)
        adjacency[edge.source, a].setdefault(role, set()).add(b)
    return adjacency


def find_alternatives(
    program: Program, facts: Iterable[Fact], *, entity: Value, observed: str
) -> tuple[tuple[Fact, ...], ...]:
    """Find other directed proofs reaching the same table, even via longer roles.

    A missing observation can still have alternatives. These are review evidence
    only. Fail the complete search if it cannot finish within the walk budget.
    """
    path = program.resolve(observed)
    entity = _identity(path.root, entity)
    roles = tuple(step.role for step in path.steps)
    destination = path.steps[-1].edge.target
    graph = _index(program, facts)
    found: list[tuple[Fact, ...]] = []
    remaining = 4096

    def visit(node: Value, tables: tuple[str, ...], trail: tuple[Fact, ...]) -> None:
        nonlocal remaining
        if tables[-1] == destination:
            if tuple(f[1] for f in trail) != roles:
                found.append(trail)
            return
        for role, targets in sorted(graph[tables[-1], node].items()):
            table = program.edges[role].target
            if table in tables:
                continue
            for target in sorted(targets):
                remaining -= 1
                if remaining < 0 or len(trail) >= _MAX_HOPS:
                    raise Clarify("graph search budget exceeded")
                visit(target, (*tables, table), (*trail, (node, role, target)))

    visit(entity, (program.root,), ())
    return tuple(found)


def audit_paths(
    program: Program,
    facts: Iterable[Fact],
    *,
    entity: Value,
    observed: str,
    proposed: str,
) -> Audit:
    """Walk both paths in a directed multigraph, including conflicting edges.

    Facts carry physical role names. The role determines both endpoint tables.
    Only compare paths ending at the same type. There is no write or promotion.
    """
    left, right = program.resolve(observed), program.resolve(proposed)
    if left.steps[-1].edge.target != right.steps[-1].edge.target:
        raise Clarify("different endpoint tables")
    entity = _identity(left.root, entity)
    adjacency = _index(program, facts)

    def walk(path: Path) -> tuple[tuple[Fact, ...], bool]:
        trail: list[Fact] = []
        node = entity
        for step in path.steps:
            targets = adjacency[step.edge.source, node].get(step.role, set())
            trail.extend((node, step.role, t) for t in sorted(targets))
            if len(targets) != 1:
                return tuple(trail), len(targets) > 1
            node = trail[-1][2]
        return tuple(trail), False

    actual, bad_left = walk(left)
    alternative, bad_right = walk(right)
    if bad_left or bad_right:
        return Audit("nonfunctional", actual, alternative)
    if len(actual) != len(left.steps) or len(alternative) != len(right.steps):
        return Audit("unknown", actual, alternative)
    if actual[-1][2] != alternative[-1][2]:
        return Audit("counterexample", actual, alternative)
    return Audit("agreement", actual, alternative)
