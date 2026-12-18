"""Atomic PostgreSQL repository for authoritative agent-memory revisions."""

from __future__ import annotations

import hashlib
import json
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Iterator, Mapping, Protocol

from .contracts import MemoryRevision
from .models import CausalToken


class Cursor(Protocol):
    def execute(self, query: str, params: tuple[Any, ...] = ()) -> Any: ...
    def fetchone(self) -> tuple[Any, ...] | None: ...
    def fetchall(self) -> list[tuple[Any, ...]]: ...
    def __enter__(self) -> "Cursor": ...
    def __exit__(self, *args: object) -> None: ...


class Connection(Protocol):
    def cursor(self) -> Cursor: ...
    def __enter__(self) -> "Connection": ...
    def __exit__(self, *args: object) -> None: ...


class CommitPhaseObserver(Protocol):
    """Receive bounded commit-phase timings without customer identifiers."""

    def record(self, phase: str, elapsed_ms: float, outcome: str) -> None: ...


@dataclass(frozen=True, slots=True)
class MemoryCommitResult:
    applied: bool
    revision: MemoryRevision
    causal_token: CausalToken


class StaleAuthoritativeMemoryError(RuntimeError):
    """Raised when a caller requires a sequence not committed in PostgreSQL."""


class ProjectionFencingError(RuntimeError):
    """Raised when a stale projector attempts to acknowledge graph writes."""


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


class PostgreSQLMemoryRepository:
    """Commit revision, idempotency receipt, and projection outbox atomically."""

    def __init__(
        self,
        connection_factory: Callable[[], Connection],
        *,
        phase_observer: CommitPhaseObserver | None = None,
        close_callback: Callable[[], None] | None = None,
    ) -> None:
        self._connection_factory = connection_factory
        self._phase_observer = phase_observer
        self._close_callback = close_callback

    @classmethod
    def connect(
        cls,
        dsn: str,
        *,
        phase_observer: CommitPhaseObserver | None = None,
    ) -> "PostgreSQLMemoryRepository":
        if not dsn.strip():
            raise ValueError("PostgreSQL DSN is required")
        try:
            import psycopg
        except ImportError as exc:
            raise ImportError(
                "PostgreSQL memory requires the optional psycopg dependency"
            ) from exc
        return cls(lambda: psycopg.connect(dsn), phase_observer=phase_observer)

    @classmethod
    def connect_pool(
        cls,
        dsn: str,
        *,
        min_size: int = 4,
        max_size: int = 16,
        timeout: float = 30.0,
        phase_observer: CommitPhaseObserver | None = None,
    ) -> "PostgreSQLMemoryRepository":
        """Create a repository backed by a bounded Psycopg connection pool."""

        if not dsn.strip():
            raise ValueError("PostgreSQL DSN is required")
        if min_size < 0 or max_size < 1 or min_size > max_size:
            raise ValueError("pool sizes must satisfy 0 <= min_size <= max_size")
        try:
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise ImportError(
                "PostgreSQL pooling requires the psycopg pool extra"
            ) from exc
        pool = ConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            open=True,
        )
        return cls(
            pool.connection,
            phase_observer=phase_observer,
            close_callback=pool.close,
        )

    def close(self) -> None:
        """Release repository-owned resources; unpooled repositories are no-ops."""

        if self._close_callback is not None:
            callback, self._close_callback = self._close_callback, None
            callback()

    @contextmanager
    def _phase(self, phase: str) -> Iterator[None]:
        started = time.perf_counter()
        outcome = "ok"
        try:
            yield
        except Exception:
            outcome = "error"
            raise
        finally:
            observer = self._phase_observer
            if observer is not None:
                elapsed_ms = (time.perf_counter() - started) * 1000
                try:
                    observer.record(phase, elapsed_ms, outcome)
                except Exception:
                    # Observability must never change authoritative semantics.
                    pass

    def _allocate_strict_sequence(self, cursor: Cursor, workspace_id: str) -> int:
        """Allocate the v1 gapless workspace sequence with one steady-path write."""

        cursor.execute(
            """UPDATE agent_memory_heads
               SET next_sequence = next_sequence + 1
               WHERE workspace_id = %s
               RETURNING next_sequence - 1""",
            (workspace_id,),
        )
        head = cursor.fetchone()
        if head is not None:
            return int(head[0])

        cursor.execute(
            """INSERT INTO agent_memory_heads (workspace_id, next_sequence)
               VALUES (%s, 2) ON CONFLICT (workspace_id) DO NOTHING
               RETURNING next_sequence - 1""",
            (workspace_id,),
        )
        head = cursor.fetchone()
        if head is not None:
            return int(head[0])

        # Another writer initialized the workspace after our first UPDATE.
        cursor.execute(
            """UPDATE agent_memory_heads
               SET next_sequence = next_sequence + 1
               WHERE workspace_id = %s
               RETURNING next_sequence - 1""",
            (workspace_id,),
        )
        head = cursor.fetchone()
        if head is None:
            raise RuntimeError("memory sequence head was not created")
        return int(head[0])

    def commit_revision(
        self,
        *,
        workspace_id: str,
        memory_id: str,
        event_type: str,
        occurred_at: str,
        provenance_id: str,
        payload: Mapping[str, Any],
        idempotency_key: str,
        schema_version: str = "agent-memory.v1",
        canonical: bool = True,
        allowed_previous_event_types: tuple[str, ...] | None = None,
    ) -> MemoryCommitResult:
        required = (
            workspace_id,
            memory_id,
            event_type,
            occurred_at,
            provenance_id,
            idempotency_key,
            schema_version,
        )
        if any(not value.strip() for value in required):
            raise ValueError("memory commit identifiers are required")
        payload_json = _canonical_json(payload)
        payload_hash = hashlib.sha256(payload_json.encode()).hexdigest()
        ingested_at = datetime.now(timezone.utc).isoformat()

        with self._phase("connection_scope"), self._connection_factory() as connection:
            with connection.cursor() as cursor:
                with self._phase("idempotency_lookup"):
                    cursor.execute(
                        """SELECT memory_id, revision, sequence, payload_hash
                           FROM agent_memory_idempotency
                           WHERE workspace_id = %s AND idempotency_key = %s""",
                        (workspace_id, idempotency_key),
                    )
                    receipt = cursor.fetchone()
                if receipt is not None:
                    prior_memory_id, revision, sequence, prior_hash = receipt
                    if prior_memory_id != memory_id or prior_hash != payload_hash:
                        raise ValueError(
                            "idempotency key was reused with a different payload"
                        )
                    stored = self._read_revision(
                        cursor, workspace_id, memory_id, int(revision)
                    )
                    return MemoryCommitResult(
                        applied=False,
                        revision=stored,
                        causal_token=CausalToken.for_workspace(
                            workspace_id, int(sequence)
                        ),
                    )

                # Serialize writers for one logical memory while allowing
                # unrelated memories to progress concurrently.
                with self._phase("aggregate_lock"):
                    cursor.execute(
                        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                        (f"{len(workspace_id)}:{workspace_id}{memory_id}",),
                    )
                with self._phase("sequence_allocate"):
                    sequence = self._allocate_strict_sequence(cursor, workspace_id)
                with self._phase("revision_lookup"):
                    cursor.execute(
                        """SELECT revision, event_type FROM agent_memory_revisions
                           WHERE workspace_id = %s AND memory_id = %s
                           ORDER BY revision DESC LIMIT 1""",
                        (workspace_id, memory_id),
                    )
                    row = cursor.fetchone()
                previous_revision = int(row[0] if row else 0)
                previous_event_type = str(row[1]) if row and len(row) > 1 else ""
                if allowed_previous_event_types is not None:
                    allowed = set(allowed_previous_event_types)
                    valid = (previous_revision == 0 and "__initial__" in allowed) or (
                        previous_revision > 0 and previous_event_type in allowed
                    )
                    if not valid:
                        actual = previous_event_type or "__initial__"
                        raise ValueError(
                            f"invalid memory transition from {actual} to {event_type}"
                        )
                revision = previous_revision + 1
                supersedes = previous_revision or None
                with self._phase("memory_writes"):
                    if canonical and previous_revision:
                        cursor.execute(
                            """UPDATE agent_memory_revisions SET canonical = false
                               WHERE workspace_id = %s AND memory_id = %s AND canonical""",
                            (workspace_id, memory_id),
                        )
                    cursor.execute(
                        """INSERT INTO agent_memory_revisions
                       (workspace_id, memory_id, revision, sequence, event_type,
                        occurred_at, ingested_at, provenance_id, payload, payload_hash,
                        supersedes_revision, canonical, schema_version)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s)""",
                        (
                            workspace_id,
                            memory_id,
                            revision,
                            sequence,
                            event_type,
                            occurred_at,
                            ingested_at,
                            provenance_id,
                            payload_json,
                            payload_hash,
                            supersedes,
                            canonical,
                            schema_version,
                        ),
                    )
                    cursor.execute(
                        """INSERT INTO agent_memory_outbox
                       (workspace_id, sequence, ordinal, operation, aggregate_type,
                        aggregate_id, payload) VALUES (%s, %s, 0, 'upsert',
                        'memory_revision', %s, %s::jsonb)""",
                        (workspace_id, sequence, memory_id, payload_json),
                    )
                    cursor.execute(
                        """INSERT INTO agent_memory_idempotency
                       (workspace_id, idempotency_key, memory_id, revision, sequence,
                        payload_hash) VALUES (%s, %s, %s, %s, %s, %s)""",
                        (
                            workspace_id,
                            idempotency_key,
                            memory_id,
                            revision,
                            sequence,
                            payload_hash,
                        ),
                    )
                stored = MemoryRevision(
                    workspace_id=workspace_id,
                    memory_id=memory_id,
                    revision=revision,
                    sequence=sequence,
                    event_type=event_type,
                    occurred_at=occurred_at,
                    ingested_at=ingested_at,
                    provenance_id=provenance_id,
                    payload=dict(payload),
                    supersedes_revision=supersedes,
                    canonical=canonical,
                    schema_version=schema_version,
                )
                return MemoryCommitResult(
                    applied=True,
                    revision=stored,
                    causal_token=CausalToken.for_workspace(workspace_id, sequence),
                )

    def read_revision(
        self,
        *,
        workspace_id: str,
        memory_id: str,
        at_sequence: int | None = None,
        required_causal_token: CausalToken | None = None,
    ) -> MemoryRevision | None:
        """Read the latest logical revision at or before a memory sequence."""

        if not workspace_id.strip() or not memory_id.strip():
            raise ValueError("workspace_id and memory_id are required")
        if at_sequence is not None and at_sequence < 1:
            raise ValueError("at_sequence must be positive")
        if required_causal_token is not None:
            required_causal_token.assert_workspace(workspace_id)

        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                if required_causal_token is not None:
                    cursor.execute(
                        """SELECT COALESCE(next_sequence - 1, 0)
                           FROM agent_memory_heads WHERE workspace_id = %s""",
                        (workspace_id,),
                    )
                    head = cursor.fetchone()
                    committed = int(head[0] if head else 0)
                    if committed < required_causal_token.sequence:
                        raise StaleAuthoritativeMemoryError(
                            f"committed sequence {committed} is behind required "
                            f"sequence {required_causal_token.sequence}"
                        )
                query = """SELECT revision, sequence, event_type, occurred_at,
                                  ingested_at, provenance_id, payload,
                                  supersedes_revision, canonical, schema_version
                           FROM agent_memory_revisions
                           WHERE workspace_id = %s AND memory_id = %s"""
                params: tuple[Any, ...] = (workspace_id, memory_id)
                if at_sequence is not None:
                    query += " AND sequence <= %s"
                    params += (at_sequence,)
                query += " ORDER BY sequence DESC LIMIT 1"
                cursor.execute(query, params)
                row = cursor.fetchone()
                return (
                    None
                    if row is None
                    else self._revision_from_read_row(workspace_id, memory_id, row)
                )

    def read_history(
        self,
        *,
        workspace_id: str,
        memory_id: str,
        through_sequence: int | None = None,
        limit: int = 100,
    ) -> tuple[MemoryRevision, ...]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                query = """SELECT revision, sequence, event_type, occurred_at,
                                  ingested_at, provenance_id, payload,
                                  supersedes_revision, canonical, schema_version
                           FROM agent_memory_revisions
                           WHERE workspace_id = %s AND memory_id = %s"""
                params: tuple[Any, ...] = (workspace_id, memory_id)
                if through_sequence is not None:
                    if through_sequence < 1:
                        raise ValueError("through_sequence must be positive")
                    query += " AND sequence <= %s"
                    params += (through_sequence,)
                query += " ORDER BY sequence DESC LIMIT %s"
                cursor.execute(query, params + (limit,))
                return tuple(
                    self._revision_from_read_row(workspace_id, memory_id, row)
                    for row in cursor.fetchall()
                )

    def read_outbox_batch(
        self, *, workspace_id: str, limit: int = 100
    ) -> tuple[Any, ...]:
        """Read an ordered, bounded pending projection batch."""

        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        from .agent_projection import AgentProjectionEntry

        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT sequence, ordinal, aggregate_id, payload
                       FROM agent_memory_outbox
                       WHERE workspace_id = %s AND projected_at IS NULL
                       ORDER BY sequence, ordinal LIMIT %s""",
                    (workspace_id, limit),
                )
                entries = []
                for sequence, ordinal, aggregate_id, payload in cursor.fetchall():
                    if isinstance(payload, str):
                        payload = json.loads(payload)
                    entries.append(
                        AgentProjectionEntry(
                            workspace_id=workspace_id,
                            sequence=int(sequence),
                            ordinal=int(ordinal),
                            aggregate_id=str(aggregate_id),
                            payload=dict(payload),
                        )
                    )
                return tuple(entries)

    def outbox_backlog(self, *, workspace_id: str) -> tuple[int, float]:
        """Pending outbox size and age of its oldest entry, in seconds.

        This is what makes a stalled projector observable *before* anything
        pages: the SeochoProjectionStalled alert joins pending > 0 with
        oldest-age > 60s, and both gauges were previously never fed.
        """

        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT count(*),
                              COALESCE(EXTRACT(EPOCH FROM (now() - min(created_at))), 0.0)
                       FROM agent_memory_outbox
                       WHERE workspace_id = %s AND projected_at IS NULL""",
                    (workspace_id,),
                )
                pending, oldest_age = cursor.fetchone()
                return int(pending), float(oldest_age)

    def acknowledge_projection(
        self,
        *,
        workspace_id: str,
        projection: str,
        applied_sequence: int,
        entries: tuple[Any, ...],
        fencing_token: int = 0,
    ) -> None:
        """Atomically mark exactly one batch and advance a monotonic watermark."""

        if applied_sequence < 1 or not entries:
            raise ValueError("a non-empty applied projection batch is required")
        if fencing_token < 0:
            raise ValueError("fencing_token cannot be negative")
        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                if len(entries) == 1:
                    entry = entries[0]
                    cursor.execute(
                        """UPDATE agent_memory_outbox SET projected_at = now()
                           WHERE workspace_id = %s AND sequence = %s AND ordinal = %s
                             AND projected_at IS NULL""",
                        (workspace_id, entry.sequence, entry.ordinal),
                    )
                else:
                    # Zip the keys to preserve gaps. Lock overlapping batches
                    # in outbox order even when the join plan changes.
                    cursor.execute(
                        """WITH pending AS (
                               SELECT o.workspace_id, o.sequence, o.ordinal
                               FROM agent_memory_outbox AS o
                               JOIN unnest(%s::bigint[], %s::integer[]) AS batch(seq, ord)
                                 ON o.sequence = batch.seq AND o.ordinal = batch.ord
                               WHERE o.workspace_id = %s AND o.projected_at IS NULL
                               ORDER BY o.sequence, o.ordinal FOR UPDATE OF o
                           )
                           UPDATE agent_memory_outbox AS target SET projected_at = now()
                           FROM pending
                           WHERE target.workspace_id = pending.workspace_id
                             AND target.sequence = pending.sequence
                             AND target.ordinal = pending.ordinal""",
                        (
                            [entry.sequence for entry in entries],
                            [entry.ordinal for entry in entries],
                            workspace_id,
                        ),
                    )
                cursor.execute(
                    """INSERT INTO agent_projection_watermarks
                       (workspace_id, projection, applied_sequence, fencing_token)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (workspace_id, projection) DO UPDATE
                       SET applied_sequence = GREATEST(
                               agent_projection_watermarks.applied_sequence,
                               EXCLUDED.applied_sequence),
                           fencing_token = EXCLUDED.fencing_token,
                           updated_at = now()
                       WHERE agent_projection_watermarks.fencing_token
                             <= EXCLUDED.fencing_token
                       RETURNING fencing_token""",
                    (workspace_id, projection, applied_sequence, fencing_token),
                )
                if cursor.fetchone() is None:
                    raise ProjectionFencingError(
                        "stale projector fencing token was rejected"
                    )

    def assert_projection_fence(
        self, *, workspace_id: str, projection: str, fencing_token: int
    ) -> None:
        """Reject a known-stale worker before it mutates the graph."""
        if fencing_token < 0:
            raise ValueError("fencing_token cannot be negative")
        with self._connection_factory() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """SELECT fencing_token FROM agent_projection_watermarks
                       WHERE workspace_id = %s AND projection = %s""",
                    (workspace_id, projection),
                )
                row = cursor.fetchone()
                if row is not None and int(row[0]) > fencing_token:
                    raise ProjectionFencingError(
                        "stale projector fencing token was rejected before graph write"
                    )

    @staticmethod
    def _revision_from_read_row(
        workspace_id: str, memory_id: str, row: tuple[Any, ...]
    ) -> MemoryRevision:
        payload = row[6]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return MemoryRevision(
            workspace_id=workspace_id,
            memory_id=memory_id,
            revision=int(row[0]),
            sequence=int(row[1]),
            event_type=str(row[2]),
            occurred_at=str(row[3]),
            ingested_at=str(row[4]),
            provenance_id=str(row[5]),
            payload=dict(payload),
            supersedes_revision=None if row[7] is None else int(row[7]),
            canonical=bool(row[8]),
            schema_version=str(row[9]),
        )

    @staticmethod
    def _read_revision(
        cursor: Cursor, workspace_id: str, memory_id: str, revision: int
    ) -> MemoryRevision:
        cursor.execute(
            """SELECT sequence, event_type, occurred_at, ingested_at, provenance_id,
                      payload, supersedes_revision, canonical, schema_version
               FROM agent_memory_revisions
               WHERE workspace_id = %s AND memory_id = %s AND revision = %s""",
            (workspace_id, memory_id, revision),
        )
        row = cursor.fetchone()
        if row is None:
            raise RuntimeError("idempotency receipt references a missing revision")
        payload = row[5]
        if isinstance(payload, str):
            payload = json.loads(payload)
        return MemoryRevision(
            workspace_id=workspace_id,
            memory_id=memory_id,
            revision=revision,
            sequence=int(row[0]),
            event_type=str(row[1]),
            occurred_at=str(row[2]),
            ingested_at=str(row[3]),
            provenance_id=str(row[4]),
            payload=dict(payload),
            supersedes_revision=None if row[6] is None else int(row[6]),
            canonical=bool(row[7]),
            schema_version=str(row[8]),
        )


__all__ = [
    "CommitPhaseObserver",
    "MemoryCommitResult",
    "PostgreSQLMemoryRepository",
    "StaleAuthoritativeMemoryError",
]
