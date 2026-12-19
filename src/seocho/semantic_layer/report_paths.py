"""Resolve physical columns against a trusted, versioned relationship graph."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from .role_sql import Clarify, CompositeEdge, Edge
from .verified_sql import Dataset, Plan, Value


@dataclass(frozen=True)
class Column:
    table: str
    name: str
    # None requests discovery. An empty explicit path means the fact itself.
    path: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Lookup:
    version: str
    fields: tuple[Column, ...]
    filters: tuple[tuple[Column, Value], ...] = ()
    metric: str = ""
    unit: str = ""


def resolve(data: Dataset, request: Lookup) -> Plan:
    """Resolve each occurrence separately, then let compile_plan verify all keys.

    Only host-approved fields are executable. A parallel or longer alternative
    still requires a role, even when only one of the paths has a named field.
    """
    cat = data.catalog
    if not request.version or request.version != cat.version:
        raise Clarify("stale catalog")
    if len(request.fields) > 8 or len(request.filters) > 8:
        raise Clarify("invalid lookup shape")
    edges: dict[str, list[tuple[str, Edge | CompositeEdge]]] | None = None

    found: dict[str, tuple[str, ...]] = {}
    remaining = 4096

    def discover(target: str) -> tuple[str, ...]:
        nonlocal edges, remaining
        if target == data.table:
            return ()
        if edges is None:
            if len(cat.edges) > 4096:
                raise Clarify("relationship index budget exceeded")
            edges = defaultdict(list)
            for name, edge in cat.edges.items():
                edges[edge.source].append((name, edge))
        if target in found:
            return found[target]
        stack: list[tuple[str, tuple[str, ...], tuple[str, ...]]] = [
            (data.table, (data.table,), ())
        ]
        while stack:
            table, seen, path = stack.pop()
            if table == target:
                if target in found:
                    raise Clarify("ambiguous relationship, specify the role")
                found[target] = path
                continue
            for role, edge in edges[table]:
                remaining -= 1
                if remaining < 0:
                    raise Clarify("relationship search budget exceeded")
                if edge.target in seen:
                    continue
                if len(path) >= 8:
                    raise Clarify("incomplete search, specify the role")
                stack.append((edge.target, (*seen, edge.target), (*path, role)))
        if target not in found:
            raise Clarify("missing relationship")
        return found[target]

    def bind(column: Column) -> str:
        path = column.path if column.path is not None else discover(column.table)
        matches: list[str] = [
            name
            for name, field in cat.fields.items()
            if (field.table, field.column, field.role)
            == (column.table, column.name, path)
        ]
        if len(matches) != 1:
            raise Clarify("expected one approved meaning")
        return matches[0]

    return Plan(
        request.version,
        tuple(map(bind, request.fields)),
        tuple((bind(field), value) for field, value in request.filters),
        request.metric,
        request.unit,
    )
