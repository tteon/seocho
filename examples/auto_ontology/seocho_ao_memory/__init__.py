"""Trusted AO catalog adapter. The host supplies scoped catalog and read-only connections."""

from __future__ import annotations
import re
from typing import Callable, Any
from dataclasses import dataclass

try:
    from seocho.memory.agent import MetricRequest, MetricResult
    from seocho.memory.agent.types import digest, text
except ModuleNotFoundError as exc:
    if exc.name not in {"seocho", "seocho.memory", "seocho.memory.agent"}:
        raise
    raise ImportError(
        "Install both packages from the same SEOCHO checkout with "
        "'uv pip install . ./examples/auto_ontology' at the repository root."
    ) from exc


@dataclass(frozen=True)
class Definition:
    workspace: str
    source: str
    revision: str
    pin: str
    relation: str
    anchor: str
    view: str
    key: str
    term: Any
    attribute: Any


class AutoOntologyMetrics:
    def __init__(
        self,
        source_id: str,
        resolve: Callable[[MetricRequest], Definition],
        connect: Callable[..., Any],
    ) -> None:
        self.source_id = text(source_id)
        self.resolve = resolve
        self.connect = connect

    def source(self, request: MetricRequest) -> str:
        return self.source_id

    def _compile(self, r: MetricRequest) -> tuple[str, str]:
        d = self.resolve(r)
        a = d.attribute
        if (
            d.workspace,
            d.pin,
            d.source,
            d.relation,
            d.anchor,
            a.id,
            a.term_id,
            a.certified is True,
            a.review_status,
        ) != (
            r.scope.workspace_id,
            r.pin,
            self.source_id,
            r.relation,
            r.anchor,
            r.metric,
            d.term.id,
            True,
            "current",
        ):
            raise PermissionError("Unapproved aggregate")
        # AO permits a current attribute to have no expression.
        if not isinstance(a.expression, str):
            raise PermissionError("Unsupported aggregate")
        match = re.fullmatch(
            r"(sum|count)\(([A-Za-z_][A-Za-z0-9_]*)\)", a.expression, re.I | re.ASCII
        )
        if not match or not all(
            re.fullmatch("[A-Za-z_][A-Za-z0-9_]*", i) for i in [d.view, d.key]
        ):
            raise PermissionError("Unsupported aggregate")
        sql = (
            f'SELECT {match[1].upper()}("{match[2]}") FROM public."{d.view}" '
            f'WHERE workspace_id=%s AND "{d.key}"=%s HAVING COUNT(*) > 0'
        )
        return sql, digest(text(d.revision), a.id, a.term_id, d.pin, sql)

    def evaluate(self, request: MetricRequest) -> MetricResult | None:
        sql, revision = self._compile(request)
        with self.connect(request.scope) as conn:
            # The transaction-local settings must cover the aggregate too.
            if getattr(conn, "autocommit", None) is not False:
                raise PermissionError("A transactional connection is required")
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute("SET LOCAL statement_timeout = '5s'")
            row = conn.execute(
                sql, (request.scope.workspace_id, request.entity)
            ).fetchone()
        if row is None or row[0] is None:
            return None
        return MetricResult(str(row[0]), self.source_id, revision, request.metric)

    def current(self, request: MetricRequest, result: MetricResult) -> bool:
        return self._compile(request)[1] == result.revision
