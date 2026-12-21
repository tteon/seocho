"""Compile reviewed functional compositions for the ontology agent.

Only the host constructs a Program, from a verified model and role mapping.
Alternative paths are for offline review. They never resolve a missing binding.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from typing import Any, Literal
from urllib.parse import quote

from seocho.memory.agent.types import (
    Binding,
    MetricRequest,
    MetricResult,
    Policy,
    digest,
    text,
)

from .ossie_import import _foreign_keys
from .role_sql import Catalog, Clarify, Edge, Field, ident
from .verified_sql import Dataset, Plan, Value, _execute, compile_plan

Kind = Literal["INTEGER", "TEXT", "CHAR", "UUID"]
# Project the anchor and every hop within the verified compiler’s eight columns.
_MAX_HOPS = 7


@dataclass(frozen=True)
class Entity:
    label: str
    key: str
    kind: Kind

    def identity(self, value: Value) -> Value:
        """Map stored CHAR padding to the unpadded agent identity at every hop."""
        if self.kind != "CHAR":
            return value
        if not isinstance(value, str):
            raise Clarify("expected a character identity")
        return text(value.rstrip(" "))


@dataclass(frozen=True)
class Step:
    role: str
    edge: Edge
    target: Entity


@dataclass(frozen=True)
class Path:
    """Resolved, immutable execution dependencies of one named relationship."""

    relation: str
    root: Entity
    steps: tuple[Step, ...]

    @property
    def metric(self) -> str:
        # Independent of vocabulary pin, declaration order and descriptions.
        return "path-" + digest("functional-path-v1", asdict(self))

    def field(self, source: str) -> Field:
        """Expose this endpoint to the existing verified report compiler."""
        last = self.steps[-1]
        return Field(
            last.edge.target,
            last.target.key,
            tuple(s.role for s in self.steps),
            last.target.kind,
            source,
        )


@dataclass(frozen=True)
class Program:
    """Table identities, directed many-to-one edges and binary compositions."""

    root: str
    entities: Mapping[str, Entity]
    edges: Mapping[str, Edge]
    rules: Mapping[str, tuple[str, str]]

    def resolve(self, relation: str) -> Path:
        """Expand only this explicit relationship, in either declaration order."""
        table = self.root
        visited = {table}
        steps: list[Step] = []

        def entity(name: str) -> Entity:
            value = self.entities.get(name)
            if not value or value.kind not in ("TEXT", "INTEGER", "CHAR", "UUID"):
                raise Clarify("unknown identity")
            ident(name)
            ident(value.key)
            text(value.label)
            return value

        def expand(name: str, active: tuple[str, ...]) -> None:
            nonlocal table
            text(name)
            edge = self.edges.get(name)
            if name in self.rules:
                body = self.rules[name]
                if (
                    edge is not None
                    or name in active
                    or len(active) >= _MAX_HOPS - 1
                    or not isinstance(body, tuple)
                    or len(body) != 2
                ):
                    raise Clarify("invalid composition")
                for part in body:
                    expand(part, (*active, name))
                return
            if (
                not isinstance(edge, Edge)
                or edge.source != table
                or edge.target in visited
                or len(steps) >= _MAX_HOPS
            ):
                raise Clarify("invalid path binding")
            target = entity(edge.target)
            if edge.ref != target.key:
                raise Clarify("expected target identity")
            ident(edge.key)
            visited.add(edge.target)
            table = edge.target
            steps.append(Step(name, edge, target))

        root = entity(table)
        expand(relation, ())
        return Path(relation, root, tuple(steps))


def _lookup(
    db: Any, path: Path, request: MetricRequest, dataset: str, source: str
) -> MetricResult | None:
    key: Value = text(request.entity)
    if path.root.kind == "INTEGER":
        if not re.fullmatch(r"0|-?[1-9][0-9]{0,18}", request.entity):
            return None
        key = int(request.entity)
    root = path.steps[0].edge.source
    if not isinstance(db, sqlite3.Connection):
        database, keys = _foreign_keys(
            db, "public", [root, *(s.edge.target for s in path.steps)]
        )
        for step in path.steps:
            e = step.edge
            signature = (
                f"{database}.public.{e.source}",
                f"{database}.public.{e.target}",
                ((e.key, e.ref),),
            )
            if signature not in keys:
                raise Clarify("missing physical relationship")
    fields = {"anchor": Field(root, path.root.key, (), path.root.kind, source)}
    for i in range(1, len(path.steps) + 1):
        fields[f"hop_{i}"] = Path(path.relation, path.root, path.steps[:i]).field(
            source
        )
    cat = Catalog(request.pin, {s.role: s.edge for s in path.steps}, fields, {})
    data = Dataset(request.scope.workspace_id, dataset, root, path.root.key, cat)
    output = tuple((k, f.kind) for k, f in fields.items())
    plan = Plan(request.pin, tuple(k for k, _ in output), (("anchor", key),))
    bound = compile_plan(db, data, plan, output)
    rows = _execute(db, bound, limit=1)
    if not rows:
        return None
    (row,) = rows
    if path.root.identity(row[0]) != key:
        raise Clarify("noncanonical anchor")
    values = tuple(
        step.target.identity(value)
        for step, value in zip(path.steps, row[1:], strict=True)
    )

    def node(entity: Entity, value: Value) -> str:
        return f"{quote(entity.label, safe='')}/{quote(str(value), safe='')}"

    proof = [node(path.root, key)]
    for step, value in zip(path.steps, values, strict=True):
        proof.extend((quote(step.role, safe=""), node(step.target, value)))
    revision = digest(request.metric, bound.binding, key, values)
    return MetricResult(text(proof[-1]), source, revision, text(" > ".join(proof)))


@dataclass(frozen=True)
class InferenceMetric:
    """MetricPlugin for pinned agent routes. The host scopes each fresh snapshot."""

    workspace: str
    dataset: str
    source_id: str
    pin: str
    routes: tuple[Binding, ...]
    policy: Policy
    snapshot: Callable[[MetricRequest], AbstractContextManager[tuple[Any, Program]]]

    def source(self, request: MetricRequest) -> str:
        if (
            request.scope.workspace_id != self.workspace
            or not self.pin
            or request.pin != self.pin
            or request.anchor != "source"
            or not request.metric
            or not any(
                (route.relation, route.anchor, route.metric)
                == (request.relation, request.anchor, request.metric)
                for route in self.routes
            )
        ):
            raise PermissionError("unapproved inference route")
        grant = self.policy(request.scope)
        if grant.version != request.policy_version:
            raise PermissionError("stale grant")
        grant.require(self.source_id)
        return text(self.source_id)

    def evaluate(self, request: MetricRequest) -> MetricResult | None:
        source = self.source(request)
        with self.snapshot(request) as (db, program):
            try:
                path = program.resolve(request.relation)
                if path.metric != request.metric:
                    return None
                self.source(request)
                result = _lookup(db, path, request, self.dataset, source)
            except ValueError:
                # Invalid bindings, incomplete proofs and NULLs all abstain.
                return None
        self.source(request)
        return result

    def current(self, request: MetricRequest, result: MetricResult) -> bool:
        return self.evaluate(request) == result
