"""Typed projections and grouped sums on caller-authorized read snapshots."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from seocho.memory.agent.types import digest, text

from .role_sql import Catalog, Clarify, Edge, Field, _bind_fields, ident

Value = str | int
Output = tuple[tuple[str, str], ...]
_TYPES = {"INTEGER": int, "TEXT": str, "CHAR": str, "UUID": str}


@dataclass(frozen=True)
class Dataset:
    workspace_id: str
    dataset_id: str
    table: str
    key: str | tuple[str, ...]
    catalog: Catalog


@dataclass(frozen=True)
class Plan:
    version: str
    fields: tuple[str, ...]
    filters: tuple[tuple[str, Value], ...] = ()
    metric: str = ""
    unit: str = ""


@dataclass(frozen=True)
class Change:
    field: str
    before: Value | None
    after: Value | None


def revise(plan: Plan, changes: tuple[Change, ...]) -> Plan:
    """Compare and set per filter. An omitted field always survives."""
    values = dict(plan.filters)
    if len(values) != len(plan.filters) or len({c.field for c in changes}) != len(
        changes
    ):
        raise Clarify("duplicate filter")
    for change in changes:
        current = values.get(change.field)
        if type(current) is not type(change.before) or current != change.before:
            raise Clarify("prior filter does not match")
        if current is None:
            raise Clarify("new filters require a new report")
        if change.after is None:
            del values[change.field]
        else:
            if type(change.after) is not type(current):
                raise Clarify("filter type changed")
            values[change.field] = change.after
    return replace(plan, filters=tuple(values.items()))


@dataclass(frozen=True)
class Bound:
    sql: str
    args: tuple[Value, ...]
    output: Output
    paths: tuple[tuple[str, ...], ...]
    sources: tuple[str, ...]
    binding: str
    guard: str


class _Schema:
    def __init__(self, cursor: Any, db: Any):
        self.cursor = cursor
        self.tables: dict[str, dict[str, tuple[str, bool]]] = {}
        self.namespace: Literal["main", "public"]
        if isinstance(db, sqlite3.Connection):
            cursor.execute("PRAGMA query_only")
            if not db.in_transaction or not cursor.fetchone()[0]:
                raise Clarify("requires a read-only transaction")
            self.namespace, self.marker = "main", "?"
        else:
            cursor.execute(
                "SELECT current_setting('transaction_read_only'), "
                "current_setting('transaction_isolation')"
            )
            readonly, level = cursor.fetchone()
            if (
                readonly != "on"
                or level not in ("repeatable read", "serializable")
                or db.autocommit
            ):
                raise Clarify("requires a stable read-only transaction")
            self.namespace, self.marker = "public", "%s"

    def columns(self, table: str) -> dict[str, tuple[str, bool]]:
        if table not in self.tables:
            ident(table)
            if self.namespace == "main":
                self.cursor.execute(f"PRAGMA main.table_info({ident(table)})")
                cols = {
                    r[1]: (r[2].upper(), bool(r[5])) for r in self.cursor.fetchall()
                }
            else:
                self.cursor.execute(
                    """
                    SELECT a.attname,
                           CASE WHEN t.typnamespace='pg_catalog'::regnamespace THEN t.typname END,
                           COALESCE(a.attnum = ANY(k.conkey), false)
                    FROM pg_catalog.pg_attribute a
                    JOIN pg_catalog.pg_class c ON a.attrelid=c.oid
                    JOIN pg_catalog.pg_namespace n ON c.relnamespace=n.oid
                    JOIN pg_catalog.pg_type t ON a.atttypid=t.oid
                    LEFT JOIN pg_catalog.pg_constraint k ON k.conrelid=c.oid AND k.contype='p'
                    WHERE n.nspname='public' AND c.relname=%s
                    AND (c.relkind='p' OR (c.relkind='r' AND NOT c.relhassubclass)) AND a.attnum>0 AND NOT a.attisdropped
                """,
                    (table,),
                )
                kinds = {
                    "int2": "INTEGER",
                    "int4": "INTEGER",
                    "int8": "INTEGER",
                    "text": "TEXT",
                    "varchar": "TEXT",
                    "bpchar": "CHAR",
                    "uuid": "UUID",
                }
                cols = {
                    name: (kinds.get(kind, ""), pk)
                    for name, kind, pk in self.cursor.fetchall()
                }
            self.tables[table] = cols
        return self.tables[table]

    def kind(self, table: str, column: str) -> str:
        ident(column)
        kind = self.columns(table).get(column, ("", False))[0]
        if not kind or (self.namespace == "main" and kind not in ("TEXT", "INTEGER")):
            raise Clarify("unknown or unsupported column")
        return kind

    def parameter(self, field: Field) -> str:
        # Preserve fixed-width comparison rules without truncating to CHAR(1).
        if field.kind == "CHAR":
            return "CAST(%s AS pg_catalog.bpchar)"
        if field.kind == "UUID":
            return "CAST(%s AS pg_catalog.uuid)"
        return self.marker

    def primary(self, table: str, key: str | tuple[str, ...]) -> None:
        if isinstance(key, tuple):
            pk = {c for c, (_, primary) in self.columns(table).items() if primary}
            if (
                self.namespace != "public"
                or len(key) < 2
                or len(key) != len(pk)
                or set(key) != pk
            ):
                raise Clarify("expected the complete target primary key")
            for part in key:
                self.kind(table, part)
            return
        kind = self.kind(table, key)
        if [c for c, (_, pk) in self.columns(table).items() if pk] != [key]:
            raise Clarify("a single primary key is required for each role")
        if self.namespace == "main" and kind == "TEXT":
            # An SQLite PK index may override the column collation used by JOIN.
            column = ident(key)
            self.cursor.execute(
                f"SELECT 1 FROM main.{ident(table)} WHERE {column} IS NOT NULL "
                f"GROUP BY {column} HAVING COUNT(*) > 1 LIMIT 1"
            )
            if self.cursor.fetchone():
                raise Clarify("primary key is ambiguous under column collation")


def _validate(field: Field, value: Value) -> None:
    if type(value) is not _TYPES.get(field.kind):
        raise Clarify("wrong filter type")
    if field.kind == "UUID":
        try:
            if not isinstance(value, str) or str(UUID(value)) != value:
                raise ValueError
        except ValueError as exc:
            raise Clarify("canonical UUID required") from exc
    if isinstance(value, int) and not -(2**63) <= value < 2**63:
        raise Clarify("out of range")
    if isinstance(value, str) and ("\x00" in value or len(value) > 1024):
        raise Clarify("invalid text filter")


def check_projection(names: tuple[str, ...], expected: tuple[str, ...]) -> None:
    """Validate ordered semantic names from an explicit projection or cursor."""
    if not expected or len(set(expected)) != len(expected) or names != expected:
        raise Clarify("projection differs from requested columns or order")


def compile_plan(db: Any, data: Dataset, plan: Plan, expected: Output) -> Bound:
    """Compile on the host's stable SQLite or PostgreSQL DB-API snapshot."""
    cat = data.catalog
    if not cat.version or plan.version != cat.version:
        raise Clarify("stale catalog")
    if (
        len(plan.fields) > 8
        or len(plan.filters) > 8
        or not (plan.fields or plan.metric)
        or len(set(plan.fields)) != len(plan.fields)
        or len(dict(plan.filters)) != len(plan.filters)
        or bool(plan.unit) != bool(plan.metric)
        or plan.metric in plan.fields
    ):
        raise Clarify("invalid report shape")
    names = plan.fields + tuple(k for k, _ in plan.filters)
    try:
        fields = tuple(cat.fields[n] for n in names)
        metric = cat.sums[plan.metric] if plan.metric else None
    except KeyError as exc:
        raise Clarify("unknown semantic binding") from exc
    n = len(plan.fields)
    for field, (_, value) in zip(fields[n:], plan.filters, strict=True):
        _validate(field, value)
    output = tuple(
        (key, f.kind) for key, f in zip(plan.fields, fields[:n], strict=True)
    )
    evidence = [f.evidence for f in fields]
    if metric:
        if (metric.table, metric.key, metric.unit) != (data.table, data.key, plan.unit):
            raise Clarify("wrong fact grain or unit")
        output += ((plan.metric, "INTEGER"),)
        evidence.append(metric.evidence)
    check_projection(tuple(k for k, _ in output), tuple(k for k, _ in expected))
    if expected != output:
        raise Clarify("projection differs from requested columns, order or types")
    roles = tuple(dict.fromkeys(r for field in fields for r in field.role))
    if cat.role_sources:
        if set(cat.role_sources) != set(cat.edges):
            raise Clarify("incomplete role evidence")
        evidence.extend(cat.role_sources.get(r, "") for r in roles)
    if not all(evidence):
        raise Clarify("missing source")
    sources = tuple(dict.fromkeys(text(e) for e in evidence))
    with closing(db.cursor()) as cursor:
        schema = _Schema(cursor, db)
        schema.primary(data.table, data.key)
        columns, joins, paths = _bind_fields(
            cat, data.table, fields, schema.kind, schema.namespace, schema.primary
        )
        table = f"{schema.namespace}.{ident(data.table)}"
        keys = (data.key,) if isinstance(data.key, str) else data.key
        grain = [f"a0.{ident(k)}" for k in keys]
        select = [
            f"{c} AS {ident(k)}" for c, k in zip(columns[:n], plan.fields, strict=True)
        ]
        checks = [f"{part} IS NULL" for part in grain]
        if metric:
            if schema.kind(data.table, metric.column) != "INTEGER":
                raise Clarify("integer measure required")
            amount = f"a0.{ident(metric.column)}"
            checks.append(f"{amount} IS NULL")
            if schema.namespace == "main":
                checks.append(f"typeof({amount}) <> 'integer'")
            select.append(f"SUM({amount}) AS {ident(plan.metric)}")
        guard_from = f"FROM {table} AS a0"
        if cat.role_sources and joins:
            # Check every registered hop before WHERE can hide lost facts.
            # A complete target PK makes each match unique and non-null.
            guard_from += " " + " ".join(joins)
            for i, path in enumerate(paths, 1):
                edge = cat.edges[path[-1]]
                ref = edge.ref if isinstance(edge, Edge) else edge.pairs[0][1]
                checks.append(f"a{i}.{ident(ref)} IS NULL")
        guard = f"SELECT 1 {guard_from} WHERE " + " OR ".join(checks) + " LIMIT 1"
        sql = f"SELECT {', '.join(select)} FROM {table} AS a0"
        if joins:
            sql += " " + " ".join(joins)
        if plan.filters:
            sql += " WHERE " + " AND ".join(
                f"{c} = {schema.parameter(field)}"
                for c, field in zip(columns[n:], fields[n:], strict=True)
            )
        if metric and n:
            sql += " GROUP BY " + ", ".join(columns[:n])
        if n:
            sql += " ORDER BY " + (
                ", ".join(columns[:n]) if metric else ", ".join(grain)
            )
        args = tuple(v for _, v in plan.filters)
    # Pin all used definitions, including same-version changes to role keys.
    binding = digest(
        "sql-v1",
        text(data.workspace_id),
        text(data.dataset_id),
        data.table,
        data.key,
        plan.version,
        output,
        [asdict(f) for f in fields],
        [(p, asdict(cat.edges[p[-1]])) for p in paths],
        asdict(metric) if metric else None,
    )
    if cat.role_sources:
        binding = digest(
            "registered-roles-v1", binding, [(r, cat.role_sources[r]) for r in roles]
        )
    return Bound(sql, args, output, paths, sources, binding, guard)


def _execute(
    db: Any,
    bound: Bound,
    *,
    limit: int = 100,
    before_select: Callable[[], None] | None = None,
) -> tuple[tuple[Value, ...], ...]:
    """Only for compiler output on the same transaction. Never accept wire SQL."""
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise Clarify("invalid row cap")
    with closing(db.cursor()) as cursor:
        _Schema(cursor, db)
        cursor.execute(bound.guard)
        if cursor.fetchone():
            raise Clarify("invalid grain or measure")
        if before_select is not None:
            before_select()
        cursor.execute(bound.sql + " LIMIT " + str(limit + 1), bound.args)
        check_projection(
            tuple(d[0] for d in cursor.description), tuple(k for k, _ in bound.output)
        )
        rows = cursor.fetchmany(limit + 1)
        if len(rows) > limit:
            raise Clarify("oversized result")
        result = []
        for row in rows:
            values = []
            for value, (_, kind) in zip(row, bound.output, strict=True):
                if kind == "UUID" and isinstance(value, UUID):
                    value = str(value)
                if isinstance(value, Decimal) and value == value.to_integral_value():
                    value = int(value)
                if not isinstance(value, (int, str)) or type(value) is not _TYPES[kind]:
                    raise Clarify("null or wrong result type")
                values.append(value)
            result.append(tuple(values))
        return tuple(result)
