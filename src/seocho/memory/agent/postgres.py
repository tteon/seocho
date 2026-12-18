"""PostgreSQL implementation using the existing journal and outbox schema."""

from __future__ import annotations
import json
from contextvars import ContextVar
from contextlib import contextmanager, nullcontext
from typing import Any, Iterator
from ..contracts import AnswerReceipt, MemoryRevision
from ..postgres_repository import PostgreSQLMemoryRepository
from ..postgres_schema import postgres_memory_schema_statements
from .types import now, stamp


class PostgresJournal:
    def __init__(self, dsn: str) -> None:
        self.dsn = dsn
        self._active: ContextVar[Any] = ContextVar("ontology_transaction", default=None)
        self.repo = PostgreSQLMemoryRepository(lambda: nullcontext(self.conn))

    @property
    def conn(self) -> Any:
        return self._active.get()[1]

    def install(self) -> None:
        import psycopg

        with psycopg.connect(self.dsn) as conn:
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
        import psycopg

        with psycopg.connect(self.dsn) as conn:
            conn.execute("SET LOCAL search_path TO seocho_ontology_agent")
            conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,42))", (ws,))
            token = self._active.set((ws, conn))
            try:
                yield
            finally:
                self._active.reset(token)

    def history(self, ws: str, key: str) -> tuple[MemoryRevision, ...]:
        items = []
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
