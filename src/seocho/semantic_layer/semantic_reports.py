"""A closed aggregate tool. Only schema() and query()/invoke() outputs are public."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from seocho.memory.agent import Scope

from .role_sql import Clarify
from .sql_router import Budget, Confirmed, Preview, Router
from .verified_sql import Dataset, Output, Plan

Snapshot = Callable[[Scope], AbstractContextManager[tuple[Any, Dataset]]]
_NAMES = ("metric", "dimension", "period")
_DENIED = "report_unavailable"


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(pairs)) != len(pairs):
        raise Clarify("duplicate argument")
    return dict(pairs)


@dataclass(frozen=True, repr=False)
class ApprovedReport:
    """Private host allowlist. Keep semantic labels tied to the signed-off plan."""

    key: str
    plan: Plan
    output: Output
    values: frozenset[str]

    def labels(self) -> tuple[str, str, str]:
        period = dict(self.plan.filters).get("period")
        if len(self.plan.fields) != 1 or not isinstance(period, str) or not self.values:
            raise Clarify("one reviewed dimension and a fixed period required")
        labels = (self.plan.metric, self.plan.fields[0], period)
        if not all(re.fullmatch("[a-z0-9_][a-z0-9_-]{0,62}", s) for s in labels):
            raise Clarify("invalid semantic label")
        return labels


@dataclass(frozen=True, repr=False)
class SemanticReports:
    """Bind to an authenticated consumer. The caller supplies fresh scoped snapshots."""

    router: Router
    scope: Scope
    snapshot: Snapshot
    reports: tuple[ApprovedReport, ...]
    required_filters: tuple[str, ...] = ("period",)

    def _menu(self) -> dict[tuple[str, str, str], ApprovedReport]:
        if not 1 <= len(self.reports) <= 32:
            raise Clarify("invalid menu")
        menu = {r.labels(): r for r in self.reports}
        if len(menu) != len(self.reports):
            raise Clarify("ambiguous report")
        return menu

    def _preview(self, db: Any, data: Dataset, report: ApprovedReport) -> Preview:
        preview = self.router.preview(
            self.scope,
            db,
            data,
            report.output,
            previous=report.key,
            required_filters=self.required_filters,
        )
        if preview.plan != report.plan:
            raise Clarify("report definition changed")
        return preview

    def schema(self) -> dict[str, Any] | None:
        """Advertise only a complete, currently authorized menu, or no tool."""
        try:
            menu = self._menu()
            with self.snapshot(self.scope) as (db, data):
                for report in menu.values():
                    self._preview(db, data, report)
            return {
                "type": "function",
                "function": {
                    "name": "semantic_report",
                    "description": "Request approved totals for an explicit role and period. Ask when several roles fit. Confirm the selection before releasing totals.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            name: {
                                "type": "string",
                                "enum": sorted({row[i] for row in menu}),
                            }
                            for i, name in enumerate(_NAMES)
                        },
                        "required": list(_NAMES),
                        "additionalProperties": False,
                    },
                },
            }
        except Exception:
            # Never forward database, receipt or authorization diagnostics.
            return None

    def query(self, *, metric: str, dimension: str, period: str) -> dict[str, Any]:
        """For trusted structured requests only. Use invoke for model arguments."""
        try:
            report = self._menu()[metric, dimension, period]
            with self.snapshot(self.scope) as (db, data):
                preview = self._preview(db, data, report)
                result = self.router.run(
                    self.scope,
                    db,
                    data,
                    report.output,
                    confirmed=Confirmed(preview, report.plan),
                    budget=Budget(memory_reads=3),
                    required_filters=self.required_filters,
                )
                if any(label not in report.values for label, _ in result.rows):
                    raise Clarify("unpublished dimension value")
                return {
                    "metric": metric,
                    "dimension": dimension,
                    "period": period,
                    "rows": [list(row) for row in result.rows],
                }
        except Exception:
            return {"error": _DENIED}

    def invoke(
        self, arguments: str, *, confirmed: ApprovedReport | None = None
    ) -> dict[str, Any]:
        """Model arguments are advisory. The host independently confirms one record.

        Never derive confirmed from the model output or deserialize it from the wire.
        """
        try:
            if type(arguments) is not str or len(arguments) > 1024:
                raise ValueError
            values = json.loads(arguments, object_pairs_hook=_unique)
            if (
                not isinstance(values, dict)
                or set(values) != set(_NAMES)
                or not all(type(v) is str for v in values.values())
            ):
                raise ValueError
            selection = tuple(values[name] for name in _NAMES)
            if confirmed is None:
                return {"status": "confirmation_required"}
            if (
                type(confirmed) is not ApprovedReport
                or selection != confirmed.labels()
                or self._menu().get(confirmed.labels()) != confirmed
            ):
                raise ValueError
        except (ValueError, RecursionError):
            return {"error": _DENIED}
        return self.query(**values)
