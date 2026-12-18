"""Private transaction boundary for definitions, facts and receipts."""

from __future__ import annotations
from contextlib import contextmanager, AbstractContextManager
from copy import deepcopy
from threading import RLock
from typing import Any, Iterator, Protocol

from ..contracts import AnswerReceipt, MemoryRevision
from .types import digest, effective, now, stamp, text


class Journal(Protocol):
    def lookup(self, ws: str, request: str) -> MemoryRevision | None: ...
    def atomic(self, ws: str) -> AbstractContextManager[None]: ...
    def history(self, ws: str, key: str) -> tuple[MemoryRevision, ...]: ...
    def append(
        self, ws: str, key: str, data: dict[str, Any], request: str
    ) -> MemoryRevision: ...
    def pending(self, ws: str, limit: int) -> list[Any]: ...
    def ack(self, ws: str, entries: list[Any], target: str) -> None: ...
    def record(self, answer: AnswerReceipt) -> None: ...
    def matches(
        self, ws: str, reference: str, pin: str, refs: tuple[str, ...]
    ) -> bool: ...


class InMemoryJournal:
    """Single-process reference store. The PostgreSQL adapter supplies durability."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._log: dict[str, list[MemoryRevision]] = {}
        # Share the log's revision objects. Only copies cross the journal boundary.
        # Keep single-revision keys cheap. Allocate a list on the first update.
        self._history: dict[str, dict[str, MemoryRevision | list[MemoryRevision]]] = {}
        self._writes: dict[tuple[str, str], MemoryRevision] = {}
        self._cursor: dict[str, int] = {}
        self._receipts: dict[tuple[str, str], AnswerReceipt] = {}

    def lookup(self, ws: str, request: str) -> MemoryRevision | None:
        return deepcopy(self._writes.get((ws, text(request))))

    @contextmanager
    def atomic(self, ws: str) -> Iterator[None]:
        with self._lock:
            yield

    def _entries(self, ws: str, key: str) -> tuple[MemoryRevision, ...]:
        entries = self._history.get(ws, {}).get(key)
        if entries is None:
            return ()
        return tuple(entries) if isinstance(entries, list) else (entries,)

    def history(self, ws: str, key: str) -> tuple[MemoryRevision, ...]:
        return deepcopy(self._entries(ws, key))

    def append(
        self, ws: str, key: str, data: dict[str, Any], request: str
    ) -> MemoryRevision:
        prior = self._writes.get((ws, text(request)))
        if prior:
            if prior.memory_id != key or digest(prior.payload) != digest(data):
                raise ValueError("Request ID collision")
            return deepcopy(prior)
        log = self._log.setdefault(ws, [])
        history = self._history.setdefault(ws, {})
        entries = history.get(key)
        previous = entries[-1] if isinstance(entries, list) else entries
        rev = previous.revision + 1 if previous is not None else 1
        ts = stamp(now())
        event = MemoryRevision(
            ws,
            key,
            rev,
            len(log) + 1,
            data["kind"],
            data.get("start") or ts,
            ts,
            data["source"],
            deepcopy(data),
            rev - 1 or None,
            schema_version="ontology-agent.v1",
        )
        log.append(event)
        if entries is None:
            history[key] = event
        elif isinstance(entries, list):
            entries.append(event)
        else:
            history[key] = [entries, event]
        self._writes[ws, request] = event
        return deepcopy(event)

    def pending(self, ws: str, limit: int) -> list[Any]:
        i = self._cursor.get(ws, 0)
        return deepcopy(self._log.get(ws, [])[i : i + limit])

    def ack(self, ws: str, entries: list[Any], target: str) -> None:
        self._cursor[ws] = entries[-1].sequence

    def record(self, answer: AnswerReceipt) -> None:
        self._receipts[answer.workspace_id, answer.answer_id] = answer

    def matches(self, ws: str, reference: str, pin: str, refs: tuple[str, ...]) -> bool:
        old = self._receipts.get((ws, reference))
        return bool(
            old
            and old.ontology_version == pin
            and old.usage.memory_revision_refs == refs
        )


def unarchived(entries: tuple[MemoryRevision, ...]) -> dict[int, MemoryRevision]:
    facts: dict[int, MemoryRevision] = {}
    for e in entries:
        if e.event_type == "archive":
            facts.clear()
        else:
            facts[e.revision] = e
    return facts


def fact_candidates(
    journal: Journal, ws: str, key: str, at: str, known: int | None
) -> list[MemoryRevision]:
    """Select under the journal lock. The caller still enforces access."""
    # Only the built-in store owns these private entries. Subclasses may
    # implement their own history semantics and must go through history().
    if type(journal) is InMemoryJournal and "history" not in vars(journal):
        return deepcopy(_eligible(journal._entries(ws, key), at, known))
    return _eligible(journal.history(ws, key), at, known)


def _eligible(
    entries: tuple[MemoryRevision, ...], at: str, known: int | None
) -> list[MemoryRevision]:
    active = [
        e
        for e in unarchived(entries).values()
        if (known is None or e.sequence <= known) and effective(e.payload, at)
    ]
    # A correction can suppress an older fact even if its source is hidden.
    removed = {r for e in active for r in e.payload["replaces"]}
    return [e for e in active if e.revision not in removed]
