"""Scope-bound memory operations. The journal is authoritative."""

from __future__ import annotations
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import uuid4
from ..contracts import AnswerReceipt, MemoryRevision, MemoryUsageReceipt
from ..models import CausalToken
from .graph import Change, DozerGraph, Graph
from .journal import Journal
from .types import (
    Access,
    Answer,
    MetricPlugin,
    MetricRequest,
    Policy,
    Scope,
    digest,
    effective,
    interval,
    now,
    stamp,
    text,
)
from .vocabulary import OntologyMemory, Vocabulary
from .working import Context, Notes, WorkingMemory


def slot(relation: str, anchor: str, entity: str) -> str:
    return "fact:" + digest(text(relation), text(anchor), text(entity))


@dataclass(frozen=True)
class Write:
    revision: int
    sequence: int


@dataclass(frozen=True)
class Plan:
    vocabulary: Vocabulary
    grant: Access
    entity: str
    relation: str
    anchor: str
    metric: str
    fact: MemoryRevision | None = None


class OntologyAgent:
    def __init__(
        self,
        journal: Journal,
        graph: Graph,
        access: Policy,
        metrics: MetricPlugin | None = None,
        *,
        working: Notes | None = None,
    ) -> None:
        self.journal = journal
        self.graph = graph
        self.access = access
        self.metrics = metrics
        self.ontology = OntologyMemory(journal, lambda scope: self.access(scope))
        self._work = working if working is not None else WorkingMemory()

    def _private(self, scope: Scope) -> Access:
        grant = self.access(scope)
        if not grant.notes:
            raise PermissionError("Private work unavailable")
        return grant

    @staticmethod
    def _note_partition(grant: Access) -> str:
        # A source change must isolate earlier notes even if a version is reused.
        return digest(grant.version, sorted(grant.sources))

    def resume(self, scope: Scope, previous_session: str) -> bool:
        """Move one private note to an empty session, preserving its expiry."""
        prior = replace(scope, session_id=text(previous_session))
        grant = self._private(scope)
        if previous_session not in grant.resume_from or prior == scope:
            raise PermissionError("Session unavailable")
        old = self._private(prior)
        if (old.version, old.sources) != (grant.version, grant.sources):
            raise PermissionError("Session unavailable")
        return self._work.move(prior, scope, self._note_partition(grant))

    def note(self, scope: Scope, value: str) -> None:
        self._work.put(scope, self._note_partition(self._private(scope)), value)

    def context(self, scope: Scope) -> Context:
        grant = self._private(scope)
        saved = self._work.get(scope, self._note_partition(grant))
        return Context(grant.version, saved.note)

    def _facts(self, ws: str, key: str) -> dict[int, MemoryRevision]:
        facts = {}
        for e in self.journal.history(ws, key):
            if e.event_type == "archive":
                facts.clear()
            else:
                facts[e.revision] = e
        return facts

    def remember(
        self,
        scope: Scope,
        relation: str,
        anchor: str,
        entity: str,
        value: str,
        *,
        source: str,
        span: str,
        request_id: str,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
        replaces: tuple[int, ...] = (),
    ) -> Write:
        ws = scope.workspace_id
        key = slot(relation, anchor, entity)
        with self.journal.atomic(ws):
            grant = self.access(scope)
            if not grant.write:
                raise PermissionError("Write denied")
            grant.require(source)
            if any(type(r) is not int for r in replaces):
                raise PermissionError("Replacement unavailable")
            replacements = sorted(set(replaces))
            request = "write:" + digest(
                scope.subject, scope.agent_id, scope.session_id, text(request_id)
            )
            # Preserve the original clock and ontology pin for an identical retry.
            intent = digest(
                key,
                text(value),
                text(source),
                text(span),
                replacements,
                interval(valid_from, valid_until),
            )
            prior = self.journal.lookup(ws, request)
            if prior:
                if prior.payload.get("intent") != intent:
                    raise ValueError("Request ID collision")
                return Write(prior.revision, prior.sequence)
            start = valid_from or now()
            vocab = self.ontology.select(scope, stamp(start), None)
            if not vocab or not any(
                (r.relation, r.anchor, r.metric) == (relation, anchor, "")
                for r in vocab.routes
            ):
                raise ValueError("Unknown fact binding")
            edge = vocab.schema.relationships[relation]
            left, right = entity, text(value)
            if anchor == "target":
                left, right = right, left
            nodes = []
            for label, name, ident in (
                (edge.source, left, "s"),
                (edge.target, right, "t"),
            ):
                prop = vocab.schema.nodes[label].properties.get("name")
                if not prop or not prop.unique or prop.type.value != "STRING":
                    raise ValueError("A unique string name is required")
                nodes.append(dict(id=ident, label=label, properties={"name": name}))
            if vocab.schema.validate_extraction(
                dict(
                    nodes=nodes,
                    relationships=[dict(type=relation, source="s", target="t")],
                ),
                closed=True,
            ):
                raise ValueError("Invalid fact")
            history = self._facts(ws, key)
            for revision in replacements:
                if (
                    revision not in history
                    or history[revision].provenance_id not in grant.sources
                ):
                    raise PermissionError("Replacement unavailable")
                if (
                    history[revision].payload["meaning"] != vocab.meaning
                    and not grant.review
                ):
                    raise PermissionError("Review required for changed meaning")
            data = dict(
                kind="fact",
                source=text(source),
                span=text(span),
                author=scope.subject,
                relation=relation,
                anchor=anchor,
                entity=entity,
                value=value,
                src=edge.source,
                dst=edge.target,
                pin=vocab.pin,
                meaning=vocab.meaning,
                replaces=replacements,
                intent=intent,
                **interval(start, valid_until),
            )
            e = self.journal.append(ws, key, data, request)
            return Write(e.revision, e.sequence)

    def revalidate(
        self,
        scope: Scope,
        relation: str,
        anchor: str,
        entity: str,
        revision: int,
        *,
        source: str,
        span: str,
        request_id: str,
        valid_from: datetime,
    ) -> Write:
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            grant = self.access(scope)
            facts = self._facts(ws, slot(relation, anchor, entity))
            prior = facts.get(revision)
            at = stamp(valid_from)
            if (
                not grant.review
                or type(revision) is not int
                or not prior
                or prior.provenance_id not in grant.sources
                or not effective(prior.payload, at)
            ):
                raise PermissionError("Review unavailable")
            request = "write:" + digest(
                scope.subject, scope.agent_id, scope.session_id, text(request_id)
            )
            end = prior.payload["end"]
            if not self.journal.lookup(ws, request) and any(
                revision in item.payload["replaces"]
                and (not end or item.payload["start"] < end)
                and (not item.payload["end"] or at < item.payload["end"])
                for item in facts.values()
            ):
                raise PermissionError("Review unavailable")
            return self.remember(
                scope,
                relation,
                anchor,
                entity,
                prior.payload["value"],
                source=source,
                span=span,
                request_id=request_id,
                valid_from=valid_from,
                valid_until=datetime.fromisoformat(end) if end else None,
                replaces=(revision,),
            )

    def archive(
        self, scope: Scope, relation: str, anchor: str, entity: str, *, request_id: str
    ) -> Write:
        ws = scope.workspace_id
        key = slot(relation, anchor, entity)
        with self.journal.atomic(ws):
            grant = self.access(scope)
            if not grant.review:
                raise PermissionError("Archive denied")
            grant.require(*(e.provenance_id for e in self._facts(ws, key).values()))
            e = self.journal.append(
                ws,
                key,
                dict(kind="archive", author=scope.subject, source="archive"),
                "archive:"
                + digest(
                    scope.subject, scope.agent_id, scope.session_id, text(request_id)
                ),
            )
            return Write(e.revision, e.sequence)

    def sync(self, ws: str, limit: int = 100) -> int:
        if not 1 <= limit <= 1000:
            raise ValueError("Invalid batch size")
        with self.journal.atomic(text(ws)):
            entries = self.journal.pending(ws, limit)
            changes: list[Change] = []
            for e in entries:
                if e.payload["kind"] in ("fact", "archive"):
                    key = (
                        e.memory_id if isinstance(e, MemoryRevision) else e.aggregate_id
                    )
                    changes.append((key, e.sequence, e.payload))
            # Preserve custom adapters, subclasses and per-instance apply hooks.
            if type(self.graph) is DozerGraph and "apply" not in vars(self.graph):
                self.graph.apply_batch(ws, changes)
            else:
                for key, seq, data in changes:
                    self.graph.apply(ws, key, seq, data)
            if entries:
                self.journal.ack(ws, entries, self.graph.target)
            return len(entries)

    def _plan(
        self, scope: Scope, question: str, at: str, known: int | None
    ) -> Plan | Answer:
        grant = self.access(scope)
        vocab = self.ontology.select(scope, at, known)
        parsed = vocab.parse(question) if vocab else None
        if not parsed or not vocab:
            return Answer("unsupported")
        rule, entity = parsed
        if entity == "@focus":
            entity = self.context(scope).note
            if not entity:
                return Answer("unsupported")
        try:
            key = slot(rule.relation, rule.anchor, entity)
        except ValueError:
            return Answer("unsupported")
        args = (vocab, grant, entity, rule.relation, rule.anchor, rule.metric)
        if rule.metric:
            return Plan(*args)
        facts = self._facts(scope.workspace_id, key)
        active = [
            e
            for e in facts.values()
            if (known is None or e.sequence <= known) and effective(e.payload, at)
        ]
        removed = {r for e in active for r in e.payload["replaces"]}
        visible = [
            e
            for e in active
            if e.revision not in removed and e.provenance_id in grant.sources
        ]
        if not visible:
            return Answer("unsupported")
        if any(e.payload["meaning"] != vocab.meaning for e in visible):
            return Answer("needs_revalidation")
        if len({e.payload["value"] for e in visible}) > 1:
            return Answer("conflict")
        return Plan(*args, visible[-1])

    def ask(
        self,
        scope: Scope,
        question: str,
        *,
        valid_at: datetime | None = None,
        known_at: int | None = None,
        reference: str | None = None,
    ) -> Answer:
        ws = scope.workspace_id
        try:
            text(question, 512)
        except ValueError:
            return Answer("unsupported")
        try:
            with self.journal.atomic(ws):
                p = self._plan(scope, question, stamp(valid_at or now()), known_at)
            if isinstance(p, Answer):
                return p
            vocab = p.vocabulary
            seq = vocab.sequence
            if p.fact:
                f = p.fact
                if not self.graph.read(ws, f.memory_id, f.sequence, f.payload):
                    return Answer("stale")
                seq = max(seq, f.sequence)
                value = f.payload["value"]
                source = f.provenance_id
                evidence = f.payload["span"]
                ref = f"{f.memory_id}:{f.revision}"
            elif self.metrics and known_at is None and valid_at is None:
                req = MetricRequest(
                    scope,
                    p.metric,
                    p.relation,
                    p.anchor,
                    p.entity,
                    vocab.pin,
                    p.grant.version,
                )
                source = self.metrics.source(req)
                p.grant.require(source)
                result = self.metrics.evaluate(req)
                if result is None:
                    return Answer("unsupported")
                if result.source != source or not self.metrics.current(req, result):
                    return Answer("stale")
                value = text(result.value)
                evidence = text(result.evidence)
                ref = "metric:" + digest(
                    p.metric,
                    p.entity,
                    p.relation,
                    p.anchor,
                    source,
                    text(result.revision),
                    value,
                )
            else:
                return Answer("unsupported")
            with self.journal.atomic(ws):
                again = self._plan(scope, question, stamp(valid_at or now()), known_at)
                if again != p:
                    return Answer("stale")
                self.access(scope).require(source, vocab.source)
                refs = (f"vocabulary:{vocab.revision}", ref)
                if reference is not None and not self.journal.matches(
                    ws, reference, vocab.identity, refs
                ):
                    return Answer("unsupported")
                uid = uuid4().hex
                usage = MemoryUsageReceipt(
                    ws,
                    uid,
                    refs,
                    tuple(dict.fromkeys((vocab.span, evidence))),
                    tuple(dict.fromkeys((vocab.source, source))),
                    CausalToken.for_workspace(ws, seq),
                )
                receipt = AnswerReceipt(
                    ws,
                    uid,
                    scope.session_id,
                    p.metric or p.relation,
                    "supported",
                    usage,
                    vocab.identity,
                    p.grant.version,
                    "binding-v1",
                    "deterministic",
                )
                self.journal.record(receipt)
                return Answer("supported", value, receipt)
        except PermissionError:
            return Answer("unsupported")
