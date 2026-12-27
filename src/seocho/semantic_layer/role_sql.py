"""Compile approved role paths and group integer measures by fact identity."""

import json
import re
import sqlite3
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import Literal

from seocho.memory.agent.types import MetricRequest, MetricResult, text


class Clarify(ValueError):
    """A binding, version or grain needs review before dispatch."""


def ident(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        "[A-Za-z_][A-Za-z0-9_]{0,62}", value
    ):
        raise Clarify("identifier outside the catalog grammar")
    return '"' + value + '"'


@dataclass(frozen=True)
class Edge:
    source: str
    key: str
    target: str
    ref: str


@dataclass(frozen=True)
class CompositeEdge:
    """A single PostgreSQL role with all its source/target pairs."""

    source: str
    target: str
    pairs: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if (
            len(self.pairs) < 2
            or any(len(pair) != 2 for pair in self.pairs)
            or any(
                len({pair[i] for pair in self.pairs}) != len(self.pairs) for i in (0, 1)
            )
        ):
            raise Clarify("expected distinct composite columns")


@dataclass(frozen=True)
class Field:
    table: str
    column: str
    role: tuple[str, ...]
    kind: Literal["TEXT", "INTEGER", "CHAR", "UUID"]
    evidence: str


@dataclass(frozen=True)
class Sum:
    table: str
    key: str | tuple[str, ...]
    column: str
    unit: str
    evidence: str


@dataclass(frozen=True)
class Catalog:
    version: str
    edges: Mapping[str, Edge | CompositeEdge]
    fields: Mapping[str, Field]
    sums: Mapping[str, Sum]
    # A registered role requires its own evidence and total coverage.
    role_sources: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class GroupSum:
    version: str
    metric: str
    unit: str
    dimension: str
    predicate: str
    value: str | int

    @classmethod
    def from_mapping(cls, data: Mapping[str, object]) -> "GroupSum":
        keys = ("version", "metric", "unit", "dimension", "predicate")
        if set(data) != {*keys, "value"}:
            raise Clarify("expected exactly six plan fields")
        names: dict[str, str] = {}
        for key in keys:
            name = data[key]
            if type(name) is not str or not name.strip():
                raise Clarify("missing semantic name")
            names[key] = name
        value = data["value"]
        if type(value) is not str and type(value) is not int:
            raise Clarify("expected text or integer")
        return cls(value=value, **names)


@dataclass(frozen=True)
class Compiled:
    sql: str
    args: tuple[str | int]
    paths: tuple[tuple[str, ...], ...]


def _bind_fields(
    cat: Catalog,
    base: str,
    fields: tuple[Field, ...],
    sqltype: Callable[[str, str], str],
    namespace: Literal["main", "public"],
    require_target: Callable[[str, str | tuple[str, ...]], None] | None = None,
    *,
    declared_fk: Callable[[Edge], bool] | None = None,
) -> tuple[tuple[str, ...], list[str], tuple[tuple[str, ...], ...]]:
    # Only identical role prefixes reuse aliases. Preserve co-occurrence before dedup.
    nodes: dict[tuple[str, ...], tuple[str, str]] = {(): ("a0", base)}
    joins = []
    kinds = (
        ("TEXT", "INTEGER", "CHAR", "UUID")
        if namespace == "public"
        else ("TEXT", "INTEGER")
    )

    def bind(field: Field) -> str:
        path: tuple[str, ...] = ()
        if len(field.role) > 8:
            raise Clarify("path too long")
        seen = {base}
        for role in field.role:
            edge = cat.edges.get(role)
            alias, table = nodes[path]
            if not edge or edge.source != table or edge.target in seen:
                raise Clarify("invalid role chain")
            seen.add(edge.target)
            path += (role,)
            if path in nodes:
                continue
            if isinstance(edge, CompositeEdge):
                if namespace != "public" or not require_target:
                    raise Clarify(
                        "composite roles require a verified PostgreSQL report"
                    )
                pairs = edge.pairs
                require_target(edge.target, tuple(ref for _, ref in pairs))
            else:
                pairs = ((edge.key, edge.ref),)
                if require_target:
                    require_target(edge.target, edge.ref)
            nxt = f"a{len(nodes)}"
            nodes[path] = (nxt, edge.target)
            conditions = []
            for key, ref in pairs:
                kind = sqltype(table, key)
                if kind not in kinds or kind != sqltype(edge.target, ref):
                    raise Clarify("join type")
                left = f"{alias}.{ident(key)}"
                right = f"{nxt}.{ident(ref)}"
                if namespace == "main" and (
                    require_target is not None
                    or (declared_fk and isinstance(edge, Edge) and declared_fk(edge))
                ):
                    # SQLite checks the parent collation for foreign keys.
                    # In a join the left column supplies the collation.
                    left, right = right, left
                conditions.append(f"{left} = {right}")
            joins.append(
                f"LEFT JOIN {namespace}.{ident(edge.target)} AS {nxt} ON "
                + " AND ".join(conditions)
            )
        alias, table = nodes[path]
        if (
            table != field.table
            or field.kind not in kinds
            or sqltype(table, field.column) != field.kind
        ):
            raise Clarify("unresolved role or wrong field type")
        return f"{alias}.{ident(field.column)}"

    columns = tuple(bind(field) for field in fields)
    return columns, joins, tuple(nodes)[1:]


def compile_sum(db: sqlite3.Connection, cat: Catalog, plan: GroupSum) -> Compiled:
    """Trusted immutable catalog and caller-scoped DB. One equality predicate."""
    if not cat.version or cat.version != plan.version:
        raise Clarify("stale catalog")
    try:
        metric = cat.sums[plan.metric]
        dim = cat.fields[plan.dimension]
        cond = cat.fields[plan.predicate]
    except KeyError as exc:
        raise Clarify("unknown semantic binding") from exc
    if (
        not all(f.evidence for f in (metric, dim, cond))
        or not metric.unit
        or metric.unit != plan.unit
    ):
        raise Clarify("missing provenance or incorrect unit")
    if type(plan.value) is not {"TEXT": str, "INTEGER": int}.get(cond.kind):
        raise Clarify("predicate type")
    if isinstance(plan.value, int) and not -(2**63) <= plan.value < 2**63:
        raise Clarify("integer outside SQLite range")
    schemas: dict[str, dict[str, tuple[str, int]]] = {}

    def sqltype(table: str, col: str) -> str:
        if table not in schemas:
            schemas[table] = {
                row[1]: (row[2].upper(), row[5])
                for row in db.execute(f"PRAGMA main.table_info({ident(table)})")
            }
        if col not in schemas[table]:
            raise Clarify("unbound column")
        return schemas[table][col][0]

    def declared_fk(edge: Edge) -> bool:
        # A catalog role can also point into a history table without a FK.
        # Keep its source comparison unless the whole declaration matches.
        rows = db.execute(
            f"PRAGMA main.foreign_key_list({ident(edge.source)})"
        ).fetchall()
        composite = {row[0] for row in rows if row[1] > 0}
        for key_id, _, target, source_col, target_col, *_ in rows:
            if (
                key_id in composite
                or target.lower() != edge.target.lower()
                or source_col.lower() != edge.key.lower()
            ):
                continue
            if target_col is None:
                # REFERENCES table without a column list names the primary key.
                primary = [n for n, (_, pk) in schemas[edge.target].items() if pk]
                if primary == [edge.ref]:
                    return True
            elif target_col.lower() == edge.ref.lower():
                return True
        return False

    base = metric.table
    if sqltype(base, metric.column) != "INTEGER":
        raise Clarify("expected integral measure")
    if not isinstance(metric.key, str) or cat.role_sources:
        raise Clarify("registered roles and composite grains require verified reports")
    sqltype(base, metric.key)
    if [n for n, (_, pk) in schemas[base].items() if pk] != [metric.key]:
        raise Clarify("requires a single declared primary key")
    if db.execute(
        f"SELECT 1 FROM main.{ident(base)} WHERE {ident(metric.key)} IS NULL LIMIT 1"
    ).fetchone():
        raise Clarify("null grain")
    if db.execute(
        f"SELECT 1 FROM main.{ident(base)} WHERE typeof({ident(metric.column)}) <> 'integer' LIMIT 1"
    ).fetchone():
        raise Clarify("non-integral or null measure")
    (group, where), joins, paths = _bind_fields(
        cat, base, (dim, cond), sqltype, "main", declared_fk=declared_fk
    )
    sql = (
        f"WITH facts AS (SELECT DISTINCT a0.{ident(metric.key)} AS fact_id, "
        f"{group} AS dimension, a0.{ident(metric.column)} AS amount "
        f"FROM main.{ident(base)} AS a0 "
        + " ".join(joins)
        + f" WHERE {where} = ?) SELECT dimension, SUM(amount) AS total "
        "FROM facts GROUP BY dimension ORDER BY dimension"
    )
    args = (plan.value,)
    db.execute("EXPLAIN QUERY PLAN " + sql, args).fetchall()
    return Compiled(sql, args, paths)


@dataclass(frozen=True)
class RoleMetric:
    """One approved route. The host supplies a stable, authorized read snapshot."""

    catalog: Catalog
    metric: str
    dimension: str
    predicate: str
    workspace: str
    relation: str
    anchor: str
    pin: str
    source_id: str
    snapshot: Callable[
        [MetricRequest], AbstractContextManager[tuple[sqlite3.Connection, str]]
    ]
    latest: Callable[[MetricRequest], str]

    def source(self, request: MetricRequest) -> str:
        if not self.pin or (
            request.scope.workspace_id,
            request.pin,
            request.metric,
            request.relation,
            request.anchor,
        ) != (self.workspace, self.pin, self.metric, self.relation, self.anchor):
            raise PermissionError("unapproved metric route")
        return text(self.source_id)

    def evaluate(self, request: MetricRequest) -> MetricResult | None:
        source = self.source(request)
        try:
            cat = self.catalog
            with self.snapshot(request) as (db, revision):
                if db.execute("PRAGMA query_only").fetchone()[0] != 1:
                    raise Clarify("read-only snapshot required")
                metric = cat.sums[self.metric]
                plan = GroupSum(
                    cat.version,
                    self.metric,
                    metric.unit,
                    self.dimension,
                    self.predicate,
                    request.entity,
                )
                query = compile_sum(db, cat, plan)
                rows = db.execute(query.sql, query.args).fetchmany(17)
                if (
                    not rows
                    or len(rows) > 16
                    or any(type(row[1]) is not int for row in rows)
                ):
                    return None
                value = json.dumps([list(row) for row in rows], separators=(",", ":"))
                evidence = " / ".join(
                    (
                        metric.evidence,
                        cat.fields[self.dimension].evidence,
                        cat.fields[self.predicate].evidence,
                    )
                )
                return MetricResult(text(value), source, text(revision), text(evidence))
        except (KeyError, ValueError, sqlite3.Error, TypeError):
            return None

    def current(self, request: MetricRequest, result: MetricResult) -> bool:
        return result.source == self.source(request) and result.revision == self.latest(
            request
        )
