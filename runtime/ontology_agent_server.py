"""Opt-in FastAPI host for one isolated PostgreSQL journal and DozerDB projection."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from seocho.memory.agent import (
    Access,
    DozerGraph,
    OntologyAgent,
    PostgresJournal,
    PostgresWorkingMemory,
    Scope,
)

from .identity import auth_mode, Principal, PrincipalMiddleware
from .ontology_agent_api import build_ontology_agent_router

logger = logging.getLogger(__name__)


class Grant(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    workspace_id: str
    subject: str
    agent_id: str
    session_id: str
    version: str
    sources: list[str]
    write: bool = False
    propose: bool = False
    review: bool = False
    notes: bool = False
    resume_from: list[str] = Field(default_factory=list)


class FilePolicy:
    """Read an operator-owned, atomically replaced grant list at each check."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.parser = TypeAdapter(list[Grant])

    def grants(self) -> dict[Scope, Access]:
        result = {}
        try:
            for row in self.parser.validate_json(self.path.read_bytes()):
                scope = Scope(
                    row.workspace_id, row.subject, row.agent_id, row.session_id
                )
                if scope in result:
                    raise ValueError("Duplicate scope")
                result[scope] = Access(
                    row.version,
                    frozenset(row.sources),
                    write=row.write,
                    propose=row.propose,
                    review=row.review,
                    notes=row.notes,
                    resume_from=frozenset(row.resume_from),
                )
        except (ValueError, OSError):
            raise PermissionError("Policy unavailable") from None
        return result

    def __call__(self, scope: Scope) -> Access:
        grant = self.grants().get(scope)
        if grant is None:
            raise PermissionError("Access denied")
        return grant

    def resolve(self, p: Principal) -> Scope:
        if not p.workspace_id or not p.agent_id or not p.session_id:
            raise PermissionError("Missing session claims")
        scope = Scope(p.workspace_id, p.subject, p.agent_id, p.session_id)
        self(scope)
        return scope


def project_once(agent: OntologyAgent, policy: FilePolicy) -> None:
    for workspace in sorted({s.workspace_id for s in policy.grants()}):
        try:
            agent.sync(workspace)
        except Exception:
            # Don't log provider errors containing credentials, queries or facts.
            logger.warning("Ontology projection failed for one workspace. Will retry.")


def create_app() -> FastAPI:
    """Run via uvicorn runtime.ontology_agent_server:create_app --factory."""
    from neo4j import GraphDatabase

    if auth_mode() != "token" or not os.environ.get("SEOCHO_AUTH_SECRET"):
        raise RuntimeError("Token authentication required")
    policy = FilePolicy(Path(os.environ["SEOCHO_ONTOLOGY_GRANTS"]))
    policy.grants()
    journal = PostgresJournal(os.environ["SEOCHO_POSTGRES_DSN"])
    notes = PostgresWorkingMemory(journal)
    driver = GraphDatabase.driver(
        os.environ["DOZERDB_URI"],
        auth=(os.environ["DOZERDB_USER"], os.environ["DOZERDB_PASSWORD"]),
    )
    agent = OntologyAgent(journal, DozerGraph(driver), policy, working=notes)

    async def worker(stop: asyncio.Event) -> None:
        tick = 0
        while not stop.is_set():
            try:
                await asyncio.to_thread(project_once, agent, policy)
                if tick % 60 == 0:
                    await asyncio.to_thread(notes.purge)
            except Exception:
                logger.warning("Ontology maintenance unavailable. Will retry.")
            tick += 1
            try:
                await asyncio.wait_for(stop.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        with driver:
            await asyncio.to_thread(driver.verify_connectivity)
            await asyncio.to_thread(journal.install)
            await asyncio.to_thread(notes.install)
            stop = asyncio.Event()
            task = asyncio.create_task(worker(stop))
            try:
                yield
            finally:
                stop.set()
                await task

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(PrincipalMiddleware)
    app.include_router(build_ontology_agent_router(agent, policy.resolve))
    return app
