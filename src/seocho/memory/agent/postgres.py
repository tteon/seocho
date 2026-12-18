"""PostgreSQL implementation using the existing journal and outbox schema."""

from __future__ import annotations
import json
import math
from contextvars import ContextVar
from contextlib import contextmanager, nullcontext
from typing import Any, Iterator
from ..contracts import AnswerReceipt, MemoryRevision
from ..postgres_repository import PostgreSQLMemoryRepository
from ..postgres_schema import postgres_memory_schema_statements
from .types import Scope, digest, now, stamp, text
from .working import Context


class PostgresJournal:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._pool: Any = None
        self._active: ContextVar[Any] = ContextVar("ontology_transaction", default=None)
        self.repo = PostgreSQLMemoryRepository(lambda: nullcontext(self.conn))

    @classmethod
    @contextmanager
    def pooled(
        cls, dsn: str, *, min_size: int = 1, max_size: int = 4, timeout: float = 30.0
    ) -> Iterator[PostgresJournal]:
        """Share a bounded pool for the lifetime of the calling service."""
        if not dsn.strip():
            raise ValueError("PostgreSQL DSN is required")
        if min_size < 0 or max_size < 1 or min_size > max_size:
            raise ValueError("pool sizes must satisfy 0 <= min_size <= max_size")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("pool timeout must be positive and finite")
        try:
            from psycopg_pool import ConnectionPool
        except ImportError as exc:
            raise ImportError("Journal pooling requires the postgres extra") from exc

        with ConnectionPool(
            dsn,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            open=False,
            check=ConnectionPool.check_connection,
        ) as pool:
            pool.wait(timeout=timeout)
            journal = cls(dsn)
            journal._pool = pool
            yield journal

    def _connect(self) -> Any:
        if self._pool is not None:
            return self._pool.connection()
        import psycopg

        return psycopg.connect(self.dsn)

    @property
    def conn(self) -> Any:
        return self._active.get()[1]

    def install(self) -> None:
        with self._connect() as conn:
            conn.execute("CREATE SCHEMA IF NOT EXISTS seocho_ontology_agent")
            conn.execute("SET LOCAL search_path TO seocho_ontology_agent")
            for statement in postgres_memory_schema_statements():
                conn.execute(statement)

    @contextmanager
    def atomic(self, ws: str) -> Iterator[None]:
        active = self._active.get()
        if active:
            if active[0] != ws:
                raise PermissionError("Workspace mismatch")
            yield
            return
        with self._connect() as conn:
            conn.execute("SET LOCAL search_path TO seocho_ontology_agent")
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,42))", (ws,))
            token = self._active.set((ws, conn))
            try:
                yield
            finally:
                self._active.reset(token)

    def history(self, ws: str, key: str) -> tuple[MemoryRevision, ...]:
        items: list[MemoryRevision] = []
        cutoff = None
        while True:
            rows = self.repo.read_history(
                workspace_id=ws, memory_id=key, through_sequence=cutoff, limit=1000
            )
            items.extend(rows)
            if len(rows) < 1000 or rows[-1].sequence == 1:
                return tuple(reversed(items))
            cutoff = rows[-1].sequence - 1

    def lookup(self, ws: str, request: str) -> MemoryRevision | None:
        row = self.conn.execute(
            """SELECT memory_id, sequence FROM agent_memory_idempotency
               WHERE workspace_id=%s AND idempotency_key=%s""",
            (ws, request),
        ).fetchone()
        if row is None:
            return None
        return self.repo.read_revision(
            workspace_id=ws, memory_id=row[0], at_sequence=row[1]
        )

    def append(
        self, ws: str, key: str, data: dict[str, Any], request: str
    ) -> MemoryRevision:
        return self.repo.commit_revision(
            workspace_id=ws,
            memory_id=key,
            event_type=data["kind"],
            occurred_at=data.get("start") or stamp(now()),
            provenance_id=data["source"],
            payload=data,
            idempotency_key=request,
            schema_version="ontology-agent.v1",
        ).revision

    def pending(self, ws: str, limit: int) -> list[Any]:
        return list(self.repo.read_outbox_batch(workspace_id=ws, limit=limit))

    def ack(self, ws: str, entries: list[Any], target: str) -> None:
        if self.conn.execute(
            "SELECT 1 FROM agent_projection_watermarks WHERE workspace_id=%s AND projection<>%s",
            (ws, target),
        ).fetchone():
            raise ValueError("This journal already has a projection")
        self.repo.acknowledge_projection(
            workspace_id=ws,
            projection=target,
            applied_sequence=entries[-1].sequence,
            entries=tuple(entries),
        )

    def record(self, answer: AnswerReceipt) -> None:
        u = answer.usage
        self.conn.execute(
            """INSERT INTO agent_memory_usage_receipts
            (workspace_id,answer_id,session_id,intent_id,causal_sequence,memory_revision_refs,
            evidence_refs,provenance_refs,missing_slots,support_status,ontology_version,
            policy_version,prompt_version,model)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,'[]',%s,%s,%s,%s,%s)""",
            (
                answer.workspace_id,
                answer.answer_id,
                answer.session_id,
                answer.intent_id,
                u.causal_token.sequence,
                json.dumps(u.memory_revision_refs),
                json.dumps(u.evidence_refs),
                json.dumps(u.provenance_refs),
                answer.support_status,
                answer.ontology_version,
                answer.policy_version,
                answer.prompt_version,
                answer.model,
            ),
        )

    def matches(self, ws: str, reference: str, pin: str, refs: tuple[str, ...]) -> bool:
        return bool(
            self.conn.execute(
                """SELECT 1 FROM agent_memory_usage_receipts
            WHERE workspace_id=%s AND answer_id=%s AND ontology_version=%s AND memory_revision_refs=%s::jsonb""",
                (ws, reference, pin, json.dumps(refs)),
            ).fetchone()
        )


class PostgresWorkingMemory:
    """Private expiring notes, serialized by the same per-workspace lock."""

    def __init__(
        self, journal: PostgresJournal, ttl_seconds: int = 1800, capacity: int = 1024
    ) -> None:
        if ttl_seconds < 1 or capacity < 1:
            raise ValueError("Positive lifetime and capacity required")
        self.journal = journal
        self.ttl = ttl_seconds
        self.capacity = capacity

    def install(self) -> None:
        with self.journal.atomic("install-notes"):
            self.journal.conn.execute("""
                CREATE TABLE IF NOT EXISTS working_notes (
                  workspace_id text NOT NULL, owner_key text NOT NULL,
                  note text NOT NULL, expires_at timestamptz NOT NULL,
                  PRIMARY KEY (workspace_id, owner_key)
                )""")

    def purge(self) -> None:
        with self.journal.atomic("purge-notes"):
            self.journal.conn.execute(
                "DELETE FROM working_notes WHERE expires_at <= now()"
            )

    @staticmethod
    def _key(scope: Scope, version: str) -> str:
        return digest(scope.subject, scope.agent_id, scope.session_id, version)

    def put(self, scope: Scope, version: str, value: str) -> None:
        if value != "":
            text(value, 2048)
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            db = self.journal.conn
            key = self._key(scope, version)
            db.execute(
                "DELETE FROM working_notes WHERE workspace_id=%s AND owner_key=%s",
                (ws, key),
            )
            if value:
                db.execute(
                    """INSERT INTO working_notes VALUES
                    (%s,%s,%s,clock_timestamp()+%s*interval '1 second')""",
                    (ws, key, value, self.ttl),
                )
                db.execute(
                    """DELETE FROM working_notes WHERE workspace_id=%s AND owner_key IN (
                    SELECT owner_key FROM working_notes WHERE workspace_id=%s
                    ORDER BY expires_at DESC,owner_key OFFSET %s)""",
                    (ws, ws, self.capacity),
                )

    def get(self, scope: Scope, version: str) -> Context:
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            row = self.journal.conn.execute(
                """SELECT note FROM working_notes
                WHERE workspace_id=%s AND owner_key=%s AND expires_at>clock_timestamp()""",
                (ws, self._key(scope, version)),
            ).fetchone()
            return Context(version, row[0] if row else "")

    def move(self, source: Scope, target: Scope, version: str) -> bool:
        ws = source.workspace_id
        with self.journal.atomic(ws):
            if self.get(target, version).note:
                return False
            db = self.journal.conn
            dest = self._key(target, version)
            db.execute(
                "DELETE FROM working_notes WHERE workspace_id=%s AND owner_key=%s",
                (ws, dest),
            )
            return (
                db.execute(
                    """UPDATE working_notes SET owner_key=%s
                WHERE workspace_id=%s AND owner_key=%s AND expires_at>clock_timestamp()""",
                    (dest, ws, self._key(source, version)),
                ).rowcount
                == 1
            )
