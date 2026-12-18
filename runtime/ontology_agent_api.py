"""Explicit mounting only. The server binds sessions and agent identity."""

from dataclasses import asdict
from datetime import datetime
from typing import Any, Callable
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict
from seocho.memory.agent import Binding, OntologyAgent, Scope, decode
from seocho.runtime_contract import RuntimePath
from .identity import Principal, get_principal
from .policy import require_runtime_permission


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Question(Body):
    question: str
    known_at: int | None = None
    valid_at: datetime | None = None
    reference: str | None = None


class Note(Body):
    value: str


class Slot(Body):
    relation: str
    anchor: str
    entity: str
    request_id: str


class Claim(Slot):
    source: str
    span: str
    valid_from: datetime


class Fact(Claim):
    value: str
    valid_until: datetime | None = None
    replaces: tuple[int, ...] = ()


class Review(Claim):
    revision: int


class Change(Body):
    source: str
    span: str
    valid_from: datetime


class Proposal(Change):
    ontology: dict[str, Any]
    routes: list[Binding]


class Edit(Change):
    name: str
    version: str
    description: str = ""
    question: str = ""
    anchor: str = ""
    alias: str = ""


class Candidate(Body):
    candidate: str


def build_ontology_agent_router(
    agent: OntologyAgent, resolve_scope: Callable[[Principal], Scope]
) -> APIRouter:
    router = APIRouter(prefix=RuntimePath.ONTOLOGY_AGENT)
    memory = agent.ontology

    def run(fn: Callable[[Scope], Any]) -> Any:
        try:
            principal = get_principal()
            if not principal.authenticated or not principal.workspace_id:
                raise PermissionError
            require_runtime_permission(
                "manage_memories",
                workspace_id=principal.workspace_id,
                principal=principal,
            )
            scope = resolve_scope(principal)
            if (scope.subject, scope.workspace_id) != (
                principal.subject,
                principal.workspace_id,
            ):
                raise PermissionError
            return fn(scope)
        except PermissionError:
            raise HTTPException(403, "Access denied") from None
        except (ValueError, TypeError, AttributeError, KeyError):
            raise HTTPException(400, "Invalid memory request") from None

    @router.post("/ask")
    def ask(body: Question):
        return run(lambda s: agent.ask(s, **body.model_dump()))

    @router.post("/note")
    def note(body: Note):
        return run(lambda s: agent.note(s, body.value))

    @router.get("/context")
    def context():
        return run(agent.context)

    @router.post("/remember")
    def remember(body: Fact):
        return run(lambda s: agent.remember(s, **body.model_dump()))

    @router.post("/archive")
    def archive(body: Slot):
        return run(lambda s: agent.archive(s, **body.model_dump()))

    @router.post("/revalidate")
    def revalidate(body: Review):
        return run(lambda s: agent.revalidate(s, **body.model_dump()))

    @router.post("/propose")
    def propose(body: Proposal):
        return run(
            lambda s: memory.propose(
                s,
                decode(body.ontology),
                tuple(body.routes),
                **body.model_dump(exclude={"ontology", "routes"}),
            )
        )

    @router.post("/teach")
    def teach(body: Edit):
        return run(lambda s: memory.teach(s, **body.model_dump()))

    @router.post("/approve")
    def approve(body: Candidate):
        return run(lambda s: memory.approve(s, body.candidate).identity)

    @router.post("/inspect")
    def inspect(body: Candidate):
        from seocho.memory.agent import encode

        def show(scope: Scope):
            v = memory.inspect(scope, body.candidate)
            return dict(
                schema=encode(v.schema),
                routes=v.routes,
                source=v.source,
                span=v.span,
                author=v.proposed_by,
            )

        return run(show)

    @router.get("/terms")
    def terms(
        term: str,
        valid_at: datetime | None = None,
        known_at: int | None = None,
        history: bool = False,
    ):
        def lookup(scope: Scope):
            items = (
                memory.timeline(scope, term)
                if history
                else [memory.recall(scope, valid_at=valid_at, known_at=known_at)]
            )
            return [
                dict(
                    identity=v.identity,
                    sequence=v.sequence,
                    source=v.source,
                    span=v.span,
                    reviewer=v.reviewed_by,
                    terms=[asdict(t) for t in v.lookup(term)],
                )
                for v in items
                if v
            ]

        return run(lookup)

    return router
