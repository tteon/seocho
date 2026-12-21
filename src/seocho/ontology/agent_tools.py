"""Local, machine-readable ontology operations on operator-selected inputs."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ._agent_validation import Snapshot, check, sha, validation_policy
from .oxigraph import OxigraphReadModelClient, OxigraphScopeError


@dataclass(frozen=True)
class AgentIssue:
    code: str
    hint: str
    retryable: bool = False


@dataclass(frozen=True)
class OntologyResult:
    operation: str
    workspace_id: str
    data: dict[str, Any]
    error: AgentIssue | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    def to_dict(self) -> dict[str, Any]:
        return dict(
            schema_version="seocho.ontology_agent.v1", ok=self.ok, **asdict(self)
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))


class OntologyTools:
    """Give one authorized workspace a vocabulary reader and a last-pass cache.

    The host chooses the workspace, trusted local files and private socket.
    A workspace identifier alone grants no access.
    """

    def __init__(
        self, workspace_id: str, *, expected_bundle_sha256: str | None = None
    ) -> None:
        if (
            not isinstance(workspace_id, str)
            or not workspace_id.strip()
            or workspace_id.strip() != workspace_id
            or not workspace_id.isprintable()
            or len(workspace_id) > 256
        ):
            raise ValueError(
                "Choose a nonblank workspace without surrounding whitespace."
            )
        self._workspace = workspace_id
        self._pin = expected_bundle_sha256
        self._last: tuple[str, int] | None = None

    @property
    def workspace_id(self) -> str:
        return self._workspace

    def _error(
        self,
        op: str,
        code: str,
        hint: str,
        *,
        retryable: bool = False,
        data: dict[str, Any] | None = None,
    ) -> OntologyResult:
        return OntologyResult(
            op, self.workspace_id, data or {}, AgentIssue(code, hint, retryable)
        )

    def _read(self, op: str, bundle: str | Path) -> Snapshot | OntologyResult:
        try:
            snapshot = Snapshot.read(Path(bundle))
            if self._pin is not None and snapshot.bundle_sha256 != self._pin:
                return self._error(
                    op,
                    "bundle_changed",
                    "Load the registered bundle or review a new version.",
                )
            return snapshot
        except (ValueError, TypeError, OSError, KeyError, AttributeError):
            return self._error(
                op,
                "invalid_bundle",
                "Rebuild an intact SEOCHO RDF bundle in a new directory.",
            )

    def describe(self, bundle: str | Path) -> OntologyResult:
        """List applicable class IRIs before supplying a Turtle data graph."""
        from rdflib.namespace import SH

        snap = self._read("describe", bundle)
        if isinstance(snap, OntologyResult):
            return snap
        try:
            targets = sorted(
                {str(t) for t in snap.targets().objects(None, SH.targetClass)}
            )
        except Exception:
            return self._error(
                "describe",
                "invalid_shapes",
                "Rebuild the bundle with current class targets.",
            )
        return OntologyResult(
            "describe", self.workspace_id, dict(**snap.identity(), targets=targets)
        )

    def validate(
        self, bundle: str | Path, data: str | Path, *, reuse: bool = False
    ) -> OntologyResult:
        """Validate Turtle offline. Reuse only this instance's last successful check."""
        snap = self._read("validate", bundle)
        if isinstance(snap, OntologyResult):
            return snap
        try:
            content = Path(data).read_bytes()
        except (ValueError, TypeError, OSError):
            return self._error(
                "validate", "data_unavailable", "Supply a readable local Turtle file."
            )
        try:
            policy = validation_policy()
        except ImportError:
            return self._error(
                "validate", "validator_unavailable", "Install SEOCHO with pySHACL."
            )
        info = dict(**snap.identity(), data_sha256=sha(content), policy=policy)
        key = sha(json.dumps([self.workspace_id, info], sort_keys=True).encode())
        cached = self._last
        if reuse and cached and cached[0] == key:
            report: dict[str, Any] = dict(
                status="conforms",
                typed_nodes=cached[1],
                untargeted_subjects=0,
                violations=0,
                paths=[],
                more_paths=False,
            )
            return OntologyResult(
                "validate", self.workspace_id, dict(**info, **report, reused=True)
            )
        try:
            report = check(snap, content)
        except Exception:
            return self._error(
                "validate",
                "validation_failed",
                "Check Turtle syntax and rebuild outdated shapes.",
            )
        result = dict(**info, **report, reused=False)
        if report["status"] == "vacuous":
            return self._error(
                "validate",
                "no_targets",
                "Use describe to find the expected class IRIs.",
                data=result,
            )
        if report["status"] == "partial":
            return self._error(
                "validate",
                "untargeted_subjects",
                "Declare a target class for each data subject or split the batch.",
                data=result,
            )
        if report["status"] == "violations":
            return self._error(
                "validate",
                "constraint_violation",
                "Correct the reported property paths and recheck.",
                data=result,
            )
        if reuse:
            self._last = (key, report["typed_nodes"])
        return OntologyResult("validate", self.workspace_id, result)

    def configure(
        self, bundle: str | Path, *, socket: str | Path, output: str | Path
    ) -> OntologyResult:
        """Create a new strict Oxigraph config. Starting a daemon is an operator action."""
        snap = self._read("configure", bundle)
        if isinstance(snap, OntologyResult):
            return snap
        config = dict(
            socket=str(Path(socket).absolute()),
            turtle=str(Path(bundle).absolute() / "ontology.ttl"),
            workspace_id=self.workspace_id,
            bundle_sha256=snap.bundle_sha256,
            turtle_sha256=snap.turtle_sha256,
        )
        try:
            with Path(output).open("x", encoding="utf-8") as stream:
                json.dump(config, stream, sort_keys=True)
        except (ValueError, OSError):
            return self._error(
                "configure",
                "config_unavailable",
                "Choose an unused file in a private directory.",
            )
        return OntologyResult("configure", self.workspace_id, snap.identity())

    def lookup(
        self, bundle: str | Path, term: str, *, socket: str | Path
    ) -> OntologyResult:
        """Read from a strict server. Missing or ambiguous terms never select another term."""
        if not isinstance(term, str) or not term.strip() or len(term.encode()) > 512:
            return self._error(
                "lookup",
                "invalid_term",
                "Supply a label or IRI of at most 512 UTF-8 bytes.",
            )
        snap = self._read("lookup", bundle)
        if isinstance(snap, OntologyResult):
            return snap
        try:
            if Path(socket).is_symlink():
                raise OxigraphScopeError("symlink")
            result = OxigraphReadModelClient(socket).lookup_term(
                term,
                workspace_id=self.workspace_id,
                ontology_context_hash=snap.bundle_sha256,
                expected_turtle_sha256=snap.turtle_sha256,
            )
        except OxigraphScopeError:
            return self._error(
                "lookup",
                "scope_mismatch",
                "Configure the socket for this workspace and bundle.",
            )
        except (OSError, ValueError):
            return self._error(
                "lookup",
                "socket_unavailable",
                "Check the private Oxigraph socket and daemon.",
                retryable=True,
            )
        except RuntimeError as exc:
            if str(exc) == "Oxigraph read model error: ambiguous_term":
                return self._error(
                    "lookup", "ambiguous_term", "Retry using a fully qualified IRI."
                )
            return self._error(
                "lookup", "lookup_failed", "Verify daemon version and lookup budget."
            )
        if not result.found:
            return self._error(
                "lookup",
                "term_not_found",
                "Check the exact label or class IRI with describe.",
            )
        return OntologyResult(
            "lookup",
            self.workspace_id,
            dict(
                **snap.identity(),
                uri=result.uri[1:-1]
                if result.uri
                and result.uri.startswith("<")
                and result.uri.endswith(">")
                else result.uri,
                label=result.label,
                definition=result.definition,
            ),
        )
