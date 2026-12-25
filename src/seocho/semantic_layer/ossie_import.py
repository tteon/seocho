"""Read-only checks between an Ossie conversion, AO export and report lookup.

The host supplies complete, authorized, validated JSON documents. Keep the
source even when importing only the embedded semantic model into AO.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from typing import Any

from seocho.memory.agent.types import digest, text

from ._ossie_projection import (
    Document,
    Join,
    Model,
    Pairs,
    Projection,
    Witness,
    project,
    reconcile,
)
from .report_paths import Column, Lookup, resolve
from .role_sql import Clarify, CompositeEdge
from .verified_sql import Dataset, Plan, Value, _Schema


_FKS = """
SELECT pg_catalog.current_database(), fs.nspname, f.relname, ts.nspname, t.relname,
       array_agg(fa.attname ORDER BY k.ord), array_agg(ta.attname ORDER BY k.ord),
       bool_and(fa.attnotnull AND NOT EXISTS (
           SELECT 1 FROM pg_catalog.pg_constraint nn
           WHERE nn.contype='n' AND nn.conrelid=fa.attrelid
             AND nn.conkey[1]=fa.attnum AND NOT nn.convalidated
       ))
FROM pg_catalog.pg_constraint c
JOIN pg_catalog.pg_class f ON f.oid=c.conrelid
JOIN pg_catalog.pg_namespace fs ON fs.oid=f.relnamespace
JOIN pg_catalog.pg_class t ON t.oid=c.confrelid
JOIN pg_catalog.pg_namespace ts ON ts.oid=t.relnamespace
CROSS JOIN LATERAL unnest(c.conkey,c.confkey) WITH ORDINALITY AS k(i,j,ord)
JOIN pg_catalog.pg_attribute fa ON fa.attrelid=c.conrelid AND fa.attnum=k.i
JOIN pg_catalog.pg_attribute ta ON ta.attrelid=c.confrelid AND ta.attnum=k.j
WHERE c.contype='f' AND c.convalidated AND fs.nspname=%s AND ts.nspname=%s
  AND f.relname::text = ANY(%s) AND t.relname::text = ANY(%s)
  AND COALESCE(pg_catalog.to_jsonb(c)->>'conenforced','true')='true'
GROUP BY c.oid, fs.nspname, f.relname, ts.nspname, t.relname
"""


def _foreign_keys(
    db: Any, schema: str, tables: list[str]
) -> tuple[str, dict[Join, bool]]:
    with closing(db.cursor()) as cursor:
        if _Schema(cursor, db).namespace != "public":
            raise Clarify("PostgreSQL catalog required")
        cursor.execute("SELECT pg_catalog.current_database()")
        (database,) = cursor.fetchone()
        cursor.execute(_FKS, (text(schema), text(schema), tables, tables))
        return database, {
            (
                f"{name}.{fs}.{a}",
                f"{name}.{ts}.{b}",
                tuple(sorted(zip(x, y, strict=True))),
            ): mandatory
            for name, fs, a, ts, b, x, y, mandatory in cursor.fetchall()
        }


@dataclass(frozen=True)
class Reference:
    occurrence: str
    start: str
    end: str
    attribute: str


@dataclass(frozen=True)
class Binding:
    fingerprint: str
    path: tuple[str, ...]


@dataclass(frozen=True)
class Hop:
    relationship: str
    role: str
    source: str
    target: str
    pairs: Pairs
    witnesses: tuple[Witness | None, ...]
    flags: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    status: str
    fingerprint: str
    candidates: tuple[tuple[Hop, ...], ...] = ()
    selected: tuple[str, ...] | None = None

    def check_hint(self, hints: tuple[Document, ...]) -> str:
        """Compare consecutive AO key components. Never parse arbitrary SQL."""
        if self.selected is None:
            return self.status
        route = next(path for path in self.candidates if _names(path) == self.selected)
        if len(hints) > sum(len(edge.pairs) for edge in route):
            return "ROUTE_MISMATCH"
        # A simple path cannot return to an earlier table. Group only adjacent
        # components and never join dotted identifiers to infer a namespace.
        groups: list[tuple[tuple[str, ...], set[tuple[str, str]]]] = []
        for hint in hints:
            if not isinstance(hint, Mapping):
                return "INVALID_HINT"
            if hint.get("trim", False) is not False or hint.get("method") is not None:
                return "UNSUPPORTED_HINT"
            names = tuple(
                hint.get(f"{side}_{part}", "")
                for side in ("source", "target")
                for part in ("database", "schema", "table")
            )
            pair = hint.get("source_column", ""), hint.get("target_column", "")
            if not all(isinstance(value, str) and value for value in (*names, *pair)):
                return "INVALID_HINT"
            if not groups or names != groups[-1][0]:
                groups.append((names, set()))
            if pair in groups[-1][1]:
                return "ROUTE_MISMATCH"
            groups[-1][1].add(pair)
        if len(route) != len(groups):
            return "ROUTE_MISMATCH"
        partial = False
        for edge, (tables, pairs) in zip(route, groups, strict=True):
            if tables != (*edge.source.split("."), *edge.target.split(".")):
                return "ROUTE_MISMATCH"
            if not pairs.issubset(edge.pairs):
                return "ROLE_MISMATCH"
            partial |= len(edge.pairs) != len(pairs)
        return "PARTIAL_COMPOSITE" if partial else "KEYS_MATCH"


def _names(path: tuple[Hop, ...]) -> tuple[str, ...]:
    return tuple(h.relationship for h in path)


def _hops(model: Model, view: Projection, keys: dict[Join, bool]) -> tuple[Hop, ...]:
    siblings = Counter(sig[:2] for sig in model.edges.values())
    grouped = Counter(sig[:2] for sig in view.joins)
    surviving = {sig[:2] for sig in model.edges.values() if sig in view.joins}
    result = []
    for name, sig in sorted(model.edges.items()):
        source, target, pairs = sig
        parts = tuple(((source, x), (target, y)) for x, y in pairs)
        witnesses = tuple(view.semantic.get(part) for part in parts)
        flags = []
        if len(pairs) > 1:
            flags.append("COMPOSITE")
        if siblings[sig[:2]] > 1:
            flags.append("PARALLEL_ROLE")
        if sig not in view.joins:
            flags.append("NO_GROUPED_JOIN")
            # AO can retain only one of two grouped joins between a table pair.
            # Permit recovery only when a known sibling survived and every
            # independent component and the complete database FK still match.
            if grouped[sig[:2]] != 1 or sig[:2] not in surviving:
                flags.append("UNRESOLVED_JOIN")
        if sig not in view.physical_groups and not view.physical.issuperset(parts):
            flags.append("MISSING_PHYSICAL_FK")
        if None in witnesses:
            flags.append("MISSING_SEMANTIC_FK")
        if any(w and (not w[0] or w[2] is False) for w in witnesses):
            flags.append("VETO")
        if sig not in keys:
            flags.append("UNVERIFIED_FK")
        elif keys[sig] is not True:
            flags.append("NULLABLE_FK")
        result.append(
            Hop(
                name,
                model.roles.get(name, name),
                source,
                target,
                pairs,
                witnesses,
                tuple(flags),
            )
        )
    return tuple(result)


class ImportAudit:
    """Index a single authorized model on the host's current read snapshot."""

    def __init__(
        self,
        source: Document,
        converted: Document,
        *,
        workspace_id: str,
        dataset_id: str,
        revision: str,
        exported: Document | None = None,
        db: Any = None,
        schema: str = "public",
    ) -> None:
        self._scope = text(workspace_id), text(dataset_id), text(revision)

        self._post = exported is not None
        try:
            expected = project(converted)
            model = reconcile(source, expected.terms)
            current = expected if exported is None else project(exported)
            self.projection_changed = expected != current
            self._terms = {
                node: expected.terms[term] for node, term in model.nodes.items()
            }
            names = [term.table.split(".")[-1] for term in self._terms.values()]
            self._database, keys = (
                ("", {}) if db is None else _foreign_keys(db, schema, names)
            )
            self._schema = schema
            self.hops = _hops(model, current, keys)
            self.version = digest(
                "ossie-import-v1",
                self._scope,
                self._database,
                schema,
                model.nodes,
                source,
                {name: asdict(t) for name, t in expected.terms.items()},
                [asdict(h) for h in self.hops],
                self.projection_changed,
            )
        except Clarify:
            raise
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError) as exc:
            raise Clarify("invalid or unsupported import projection") from exc

    def inspect(
        self, ref: Reference, binding: Binding | None = None, *, budget: int = 4096
    ) -> Finding:
        """Return all simple candidate paths, or no candidates on exhaustion."""
        if type(budget) is not int or not 1 <= budget <= 4096:
            raise Clarify("invalid search budget")
        fingerprint = digest(
            self.version,
            text(ref.occurrence),
            text(ref.start),
            text(ref.end),
            text(ref.attribute),
        )
        start, end = self._terms.get(ref.start), self._terms.get(ref.end)
        if not start or not end or ref.attribute not in end.fields:
            return Finding("MISSING_TERM_OR_ATTRIBUTE", fingerprint)
        if len(self.hops) > 4096:
            return Finding("SEARCH_LIMIT", fingerprint)
        adj = defaultdict(list)
        for hop in self.hops:
            adj[hop.source].append(hop)
        stack: list[tuple[str, tuple[str, ...], tuple[Hop, ...]]] = [
            (start.table, (start.table,), ())
        ]
        paths = []
        while stack:
            table, seen, path = stack.pop()
            if table == end.table:
                paths.append(path)
                continue
            for hop in adj[table]:
                budget -= 1
                if budget < 0:
                    return Finding("SEARCH_LIMIT", fingerprint)
                if hop.target in seen:
                    continue
                if len(path) >= 8:
                    return Finding("SEARCH_LIMIT", fingerprint)
                stack.append((hop.target, (*seen, hop.target), (*path, hop)))
        candidates = tuple(sorted(paths, key=_names))
        if binding is not None:
            chosen = next((p for p in paths if _names(p) == binding.path), None)
            if binding.fingerprint != fingerprint or chosen is None:
                return Finding("STALE_BINDING", fingerprint, candidates)
        elif not paths:
            return Finding("MISSING_PATH", fingerprint)
        elif len(paths) > 1:
            return Finding("AMBIGUOUS_PATH", fingerprint, candidates)
        else:
            chosen = paths[0]
        flags = {f for hop in chosen for f in hop.flags}
        if (
            self.projection_changed
            or flags - {"PARALLEL_ROLE", "COMPOSITE", "NO_GROUPED_JOIN"}
            or ("NO_GROUPED_JOIN" in flags and binding is None)
        ):
            return Finding("REVIEW", fingerprint, candidates)
        return Finding("PLAN", fingerprint, candidates, _names(chosen))

    def _failed_step(self, ref: Reference, path: tuple[str, ...]) -> int:
        """Locate a broken selection after reachability and name checks pass."""
        # Complete candidates omit a still-valid prefix when its final hop
        # disappeared. Walk the named edges themselves for the diagnostic.
        edges = {hop.relationship: hop for hop in self.hops}
        table = self._terms[ref.start].table
        end = self._terms[ref.end].table
        seen = {table}
        for step, name in enumerate(path, 1):
            hop = edges.get(name)
            if table == end or not hop or hop.source != table or hop.target in seen:
                return step
            table = hop.target
            seen.add(table)
        return len(path) + 1

    def report_column(
        self, data: Dataset, ref: Reference, binding: Binding | None = None
    ) -> Column:
        """Check against an independently approved report catalog before routing."""
        return self._checked_column(data, ref, binding)[0]

    def _checked_column(
        self, data: Dataset, ref: Reference, binding: Binding | None
    ) -> tuple[Column, Finding]:
        if (
            not self._post
            or not self._database
            or self._schema != "public"
            or self._scope != (data.workspace_id, data.dataset_id, data.catalog.version)
        ):
            raise Clarify("current PostgreSQL export and matching scope required")
        finding = self.inspect(ref, binding)
        if finding.selected is None:
            raise Clarify(finding.status)
        start, end = self._terms[ref.start], self._terms[ref.end]
        grain = (data.key,) if isinstance(data.key, str) else data.key
        if (
            start.table != f"{self._database}.public.{data.table}"
            or start.primary != grain
        ):
            raise Clarify("wrong fact table or grain")
        route = next(p for p in finding.candidates if _names(p) == finding.selected)
        for hop in route:
            edge = data.catalog.edges.get(hop.relationship)
            if edge is None:
                raise Clarify("unapproved relationship")
            pairs = (
                edge.pairs
                if isinstance(edge, CompositeEdge)
                else ((edge.key, edge.ref),)
            )
            if (
                hop.source.split(".")[1:] != ["public", edge.source]
                or hop.target.split(".")[1:] != ["public", edge.target]
                or tuple(sorted(pairs)) != hop.pairs
            ):
                raise Clarify("report keys differ from imported role")
        column = Column(
            end.table.split(".")[-1], end.fields[ref.attribute], finding.selected
        )
        resolve(data, Lookup(data.catalog.version, (column,)))
        return column, finding


@dataclass(frozen=True, repr=False)
class ImportedColumn:
    reference: Reference
    binding: Binding | None = None
    hints: tuple[Document, ...] = ()


@dataclass(frozen=True)
class HintCheck:
    occurrence: str
    status: str
    path: tuple[str, ...]


@dataclass(frozen=True, kw_only=True, repr=False)
class ImportedReport:
    """Host-owned snapshots and approvals. Hints are advisory and never executable."""

    workspace_id: str
    dataset_id: str
    revision: str
    source: Document
    converted: Document
    exported: Document
    fields: tuple[ImportedColumn, ...]
    filters: tuple[tuple[ImportedColumn, Value], ...] = ()
    metric: str = ""
    unit: str = ""

    def plan(self, db: Any, data: Dataset) -> tuple[Plan, tuple[HintCheck, ...]]:
        self._validate(data)
        audit = ImportAudit(
            self.source,
            self.converted,
            workspace_id=self.workspace_id,
            dataset_id=self.dataset_id,
            revision=self.revision,
            exported=self.exported,
            db=db,
        )
        return self._plan(data, audit)

    def _validate(self, data: Dataset) -> None:
        if (self.workspace_id, self.dataset_id, self.revision) != (
            data.workspace_id,
            data.dataset_id,
            data.catalog.version,
        ):
            raise Clarify("import scope mismatch")
        if (
            (not self.fields and not self.filters)
            or len(self.fields) > 8
            or len(self.filters) > 8
        ):
            raise Clarify("invalid imported report shape")
        items = (*self.fields, *(field for field, _ in self.filters))
        if len({item.reference.occurrence for item in items}) != len(items):
            raise Clarify("duplicate import occurrence")

    def _plan(
        self, data: Dataset, audit: ImportAudit
    ) -> tuple[Plan, tuple[HintCheck, ...]]:
        checks: list[HintCheck] = []

        def checked(item: ImportedColumn) -> Column:
            column, finding = audit._checked_column(data, item.reference, item.binding)
            path = column.path or ()
            status = (
                finding.check_hint(item.hints)
                if item.hints
                else ("NO_HINT" if path else "LOCAL")
            )
            checks.append(HintCheck(item.reference.occurrence, status, path))
            if item.binding is None:
                if status not in {
                    "LOCAL",
                    "NO_HINT",
                    "KEYS_MATCH",
                    "PARTIAL_COMPOSITE",
                }:
                    raise Clarify(status)
                # The imported route matched the approved keys. Also require
                # discovery to be unambiguous in the independent host catalog.
                return Column(column.table, column.name)
            return column

        lookup = Lookup(
            self.revision,
            tuple(checked(f) for f in self.fields),
            tuple((checked(f), value) for f, value in self.filters),
            self.metric,
            self.unit,
        )
        return resolve(data, lookup), tuple(checks)
