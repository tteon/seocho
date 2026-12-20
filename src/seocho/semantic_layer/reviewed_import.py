"""Recheck independent role choices before reusing one reviewed aggregate.

This is a host-side subset of the proposal in apache/ossie#1105. The
current model decides reachability. Only a separate approval permits SQL.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from seocho.memory.agent.types import Scope, text

from ._ossie_projection import Document
from .ossie_import import (
    Binding,
    ImportAudit,
    ImportedColumn,
    ImportedReport,
    Reference,
)
from .role_sql import Clarify
from .sql_handoff import REVIEW
from .sql_router import Budget, Confirmed, Report, Router, Usage
from .verified_sql import Dataset, Output, Value


class PathError(Clarify):
    """A prior choice cannot be used. Step numbers start at one."""

    def __init__(self, code: str, ref: Reference, step: int | None = None) -> None:
        self.code, self.reference, self.step = code, ref, step
        super().__init__(code)


@dataclass(frozen=True)
class Selection:
    reference: Reference
    path: tuple[str, ...] | None = None
    hints: tuple[Document, ...] = ()


def resolve_roles(
    audit: ImportAudit,
    dimensions: tuple[Selection, ...],
    where: Selection | None = None,
) -> tuple[ImportedColumn, ...]:
    """Resolve names on one fact branch. Returned pins are for this snapshot only."""
    items = (*dimensions, where) if where is not None else dimensions
    if not items or len(dimensions) > 8:
        raise Clarify("expected a reference and at most eight dimensions")
    seen: set[str] = set()
    for item in items:
        ref, path = item.reference, item.path
        try:
            for value in (ref.occurrence, ref.start, ref.end, ref.attribute):
                text(value)
            if path is not None:
                if not isinstance(path, tuple):
                    raise ValueError
                for name in path:
                    text(name)
        except ValueError as exc:
            raise PathError("E_INVALID_QUERY", ref) from exc
        if ref.occurrence in seen or ref.start != items[0].reference.start:
            raise PathError("E_INVALID_QUERY", ref)
        seen.add(ref.occurrence)

    # Apply precedence across the whole query, never fail on the first
    # ambiguous dimension before checking the filter's reachability.
    results = [(item, audit.inspect(item.reference)) for item in items]
    for status, code in (
        ("MISSING_TERM_OR_ATTRIBUTE", "E_NAME_NOT_FOUND"),
        ("SEARCH_LIMIT", "SEARCH_LIMIT"),
        ("MISSING_PATH", "E_NO_PATH"),
    ):
        for item, finding in results:
            if finding.status == status:
                if item is where and status == "MISSING_PATH":
                    code = "E_UNSUPPORTED_FILTER_PATH"
                raise PathError(code, item.reference)

    columns = []
    for item, finding in results:
        path = item.path
        pin = None
        if path is not None:
            if not any(
                tuple(hop.relationship for hop in route) == path
                for route in finding.candidates
            ):
                raise PathError(
                    "E_INVALID_PATH_BINDING",
                    item.reference,
                    audit._failed_step(item.reference, path),
                )
            pin = Binding(finding.fingerprint, path)
        columns.append(ImportedColumn(item.reference, pin, item.hints))
    for item, finding in results:
        if item.path is None and finding.status == "AMBIGUOUS_PATH":
            raise PathError("E_AMBIGUOUS_PATH", item.reference)
    return tuple(columns)


@dataclass(frozen=True, kw_only=True, repr=False)
class ReviewedImport:
    """Host registry entry. Never deserialize this from a model's tool arguments."""

    workspace_id: str
    dataset_id: str
    revision: str
    key: str
    dimensions: tuple[Selection, ...]
    metric: str
    unit: str
    output: Output
    where: tuple[Selection, Value] | None = None

    def run(
        self,
        router: Router,
        scope: Scope,
        db: Any,
        data: Dataset,
        *,
        source: Document,
        converted: Document,
        exported: Document,
    ) -> Report:
        """Run inside a caller-authorized snapshot covering the three documents and DB."""
        if (scope.workspace_id, data.workspace_id, data.dataset_id) != (
            self.workspace_id,
            self.workspace_id,
            self.dataset_id,
        ):
            raise PermissionError("wrong report scope")
        grant = router.policy(scope)
        grant.require(self.dataset_id, REVIEW)
        if not router.memory or not self.metric or not self.unit or exported is None:
            raise Clarify("reviewed metric and current export required")
        # Bind with the current FK evidence. Never reuse a pin from a prior
        # read or accept an advisory hint in place of a changed report key.
        current = ImportAudit(
            source,
            converted,
            workspace_id=self.workspace_id,
            dataset_id=self.dataset_id,
            revision=self.revision,
            exported=exported,
            db=db,
        )
        columns = resolve_roles(
            current, self.dimensions, self.where[0] if self.where else None
        )
        if any(
            c.binding is None and c.reference.start != c.reference.end for c in columns
        ):
            raise Clarify("saved reports require explicit relationship paths")
        imported = ImportedReport(
            workspace_id=self.workspace_id,
            dataset_id=self.dataset_id,
            revision=self.revision,
            source=source,
            converted=converted,
            exported=exported,
            fields=columns[: len(self.dimensions)],
            filters=((columns[-1], self.where[1]),) if self.where else (),
            metric=self.metric,
            unit=self.unit,
        )
        imported._validate(data)
        requested, checks = imported._plan(data, current)
        preview_usage = Usage()
        preview = router.preview(
            scope, db, data, self.output, previous=self.key, usage=preview_usage
        )
        if router.policy(scope) != grant:
            raise PermissionError("access changed before report")
        result = router.run(
            scope,
            db,
            data,
            self.output,
            confirmed=Confirmed(preview, requested),
            budget=Budget(memory_reads=3),
        )
        # Include the approval read used by preview in the combined meter.
        result.usage.memory_reads += preview_usage.memory_reads
        return replace(result, hint_checks=checks)
