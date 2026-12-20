"""Opt-in tool for an application composing Auto Ontology's FastMCP server."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Any

from seocho.memory.agent import Scope
from seocho.semantic_layer.reviewed_import import PathError, ReviewedImport
from seocho.semantic_layer.role_sql import Clarify
from seocho.semantic_layer.sql_router import Router
from seocho.semantic_layer.verified_sql import Dataset


@dataclass(frozen=True)
class Caller:
    subject: str
    client_id: str
    scopes: tuple[str, ...]


@dataclass(frozen=True, kw_only=True, repr=False)
class Snapshot:
    """Open only after the host has authorized this caller for this report ID."""

    scope: Scope
    router: Router
    report: ReviewedImport
    db: Any
    data: Dataset
    source: Mapping[str, Any]
    converted: Mapping[str, Any]
    exported: Mapping[str, Any]


OpenReport = Callable[[Caller, str], AbstractContextManager[Snapshot]]


def run_report(
    caller: Caller, report_id: str, open_report: OpenReport
) -> dict[str, Any]:
    """Use a host registry. A tool argument cannot supply SQL, identity or bindings."""
    if (
        not caller.subject
        or not isinstance(report_id, str)
        or not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", report_id)
    ):
        raise PermissionError
    with open_report(caller, report_id) as ctx:
        if ctx.scope.subject != caller.subject:
            raise PermissionError
        result = ctx.report.run(
            ctx.router,
            ctx.scope,
            ctx.db,
            ctx.data,
            source=ctx.source,
            converted=ctx.converted,
            exported=ctx.exported,
        )
        return {
            "status": "ok",
            "columns": [name for name, _ in result.output],
            "rows": [list(row) for row in result.rows],
            "unit": result.effective_plan.unit,
        }
    raise PermissionError("no result available")


def register(server: Any, open_report: OpenReport, *, client_id: str) -> None:
    """Call once on the server returned by auto_ontology_mcp.server.build_server."""
    from fastmcp.server.dependencies import get_access_token
    from fastmcp.exceptions import ToolError

    if (
        not isinstance(client_id, str)
        or not client_id.strip()
        or client_id == "unknown"
    ):
        raise ValueError("a registered client ID is required")

    @server.tool(
        name="seocho_reviewed_report",
        annotations={"readOnlyHint": True, "openWorldHint": False},
    )
    def reviewed_report(report_id: str) -> dict[str, Any]:
        """Read one host-approved report by ID. On failure request review. Never substitute a join."""
        try:
            token = get_access_token()
            if (
                not token
                or not token.subject
                or token.client_id != client_id
                or "openid" not in token.scopes
            ):
                raise PermissionError
            return run_report(
                Caller(token.subject, token.client_id, tuple(token.scopes)),
                report_id,
                open_report,
            )
        except PathError as exc:
            raise ToolError(f"Report needs review ({exc.code}).") from None
        except Clarify:
            raise ToolError("Report needs review.") from None
        except Exception:
            # Do not put database, permission or registry details on the wire.
            raise ToolError("Report unavailable.") from None
