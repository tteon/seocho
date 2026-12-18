"""Values exchanged across the ontology, journal and query boundaries."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Protocol

from ..contracts import AnswerReceipt


def digest(*parts: Any) -> str:
    raw = json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def text(value: str, limit: int = 256) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > limit
        or value != value.strip()
        or "\x00" in value
    ):
        raise ValueError("Expected nonblank bounded text")
    return value


def now() -> datetime:
    return datetime.now(timezone.utc)


def stamp(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone is required")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def interval(start: datetime | None, end: datetime | None) -> dict[str, Any]:
    if start and end and start >= end:
        raise ValueError("Invalid effective interval")
    return {
        "start": stamp(start) if start else None,
        "end": stamp(end) if end else None,
    }


def effective(data: Any, at: str) -> bool:
    return (
        data["start"] is not None
        and data["start"] <= at
        and (data["end"] is None or at < data["end"])
    )


@dataclass(frozen=True)
class Scope:
    workspace_id: str
    subject: str
    agent_id: str
    session_id: str

    def __post_init__(self) -> None:
        for value in (self.workspace_id, self.subject, self.agent_id, self.session_id):
            text(value)


@dataclass(frozen=True)
class Access:
    version: str
    sources: frozenset[str]
    write: bool = False
    propose: bool = False
    review: bool = False
    notes: bool = False
    resume_from: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        text(self.version)
        object.__setattr__(
            self, "resume_from", frozenset(text(s) for s in self.resume_from)
        )
        object.__setattr__(self, "sources", frozenset(text(s) for s in self.sources))

    def require(self, *sources: str) -> None:
        if not self.sources.issuperset(sources):
            raise PermissionError("Source unavailable")


Policy = Callable[[Scope], Access]


@dataclass(frozen=True)
class Binding:
    relation: str
    anchor: str
    questions: tuple[str, ...]
    metric: str = ""


@dataclass(frozen=True)
class Answer:
    status: str
    value: str | None = None
    receipt: AnswerReceipt | None = None


@dataclass(frozen=True)
class MetricRequest:
    scope: Scope
    metric: str
    relation: str
    anchor: str
    entity: str
    pin: str
    policy_version: str


@dataclass(frozen=True)
class MetricResult:
    value: str
    source: str
    revision: str
    evidence: str


class MetricPlugin(Protocol):
    def source(self, request: MetricRequest) -> str: ...
    def evaluate(self, request: MetricRequest) -> MetricResult | None: ...
    def current(self, request: MetricRequest, result: MetricResult) -> bool: ...


@dataclass(frozen=True)
class FactInput:
    """The content of Seocho.add is the value of this directed assertion."""

    relation: str
    anchor: str
    entity: str
    source: str
    span: str
    request_id: str
    valid_from: datetime
    valid_until: datetime | None = None
    replaces: tuple[int, ...] = ()


@dataclass(frozen=True)
class EvidenceQuery:
    """Select the reviewed memory route, optionally checking a previous answer."""

    valid_at: datetime | None = None
    known_at: int | None = None
    reference: str | None = None
