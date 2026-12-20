"""One agent defines items by origin region. Another checks it. A third reuses it."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

from seocho.memory.agent import (
    Access,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
)
from seocho.memory.agent.types import now
from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.semantic_layer.role_sql import Catalog, Clarify, Edge, Field, Sum
from seocho.semantic_layer.sql_handoff import DRAFT, REVIEW, RULE, Handoff, Reviewed
from seocho.semantic_layer.sql_router import Router
from seocho.semantic_layer.verified_sql import Change, Dataset, Plan

AUTHOR, REVIEWER, READER = (
    Scope("demo", name, name, "report") for name in ("analyst", "auditor", "assistant")
)
DATA = Dataset(
    "demo",
    "warehouse",
    "shipments",
    "id",
    Catalog(
        "v1",
        {r: Edge("shipments", r, "sites", "id") for r in ("origin", "destination")},
        {
            "region": Field("sites", "region", ("origin",), "TEXT", "directory"),
            "destination_region": Field(
                "sites", "region", ("destination",), "TEXT", "directory"
            ),
            "segment": Field("sites", "segment", ("origin",), "TEXT", "directory"),
            "year": Field("shipments", "year", (), "INTEGER", "calendar"),
        },
        {"items": Sum("shipments", "id", "pieces", "items", "dispatch")},
    ),
)
REPORT = Plan(
    "v1", ("region",), (("year", 2024), ("segment", "small")), "items", "items"
)
OUTPUT = (("region", "TEXT"), ("items", "INTEGER"))
DDL = """
CREATE TABLE sites(id INTEGER PRIMARY KEY, region TEXT, segment TEXT);
CREATE TABLE shipments(id INTEGER PRIMARY KEY, origin INTEGER, destination INTEGER,
                   year INTEGER, pieces INTEGER);
INSERT INTO sites VALUES(1,'east','small'),(2,'west','large');
INSERT INTO shipments VALUES(1,1,2,2024,100),(2,1,2,2024,100),(3,2,1,2024,90),
                        (4,1,2,2025,30),(5,2,1,2025,50);
"""


def policy(scope: Scope) -> Access:
    if scope not in (AUTHOR, REVIEWER, READER):
        raise PermissionError("unrecognized caller")
    sources = {"reports", "warehouse", "directory", "calendar", "dispatch"}
    if scope != READER:
        sources.add(DRAFT)
    if scope != AUTHOR:
        sources.add(REVIEW)
    return Access(
        "policy-v1",
        frozenset(sources),
        write=scope != READER,
        review=scope == REVIEWER,
        propose=scope == AUTHOR,
    )


def setup(agent: OntologyAgent) -> None:
    ontology = Ontology(
        "reports",
        version="1.0.0",
        nodes={
            k: NodeDef(properties={"name": P(str, unique=True)})
            for k in ("Report", "Definition")
        },
        relationships={
            RULE.relation: RelDef(
                source="Report",
                target="Definition",
                description="Digest of a report definition.",
            )
        },
    )
    candidate = agent.ontology.propose(
        AUTHOR,
        ontology,
        (RULE,),
        source="reports",
        span="report-contract-v1",
        valid_from=now(),
    )
    agent.ontology.approve(REVIEWER, candidate)


def publish(memory: Handoff, db: sqlite3.Connection) -> str:
    proposal = memory.propose(
        AUTHOR,
        db,
        DATA,
        REPORT,
        OUTPUT,
        evidence="request-1",
        allowed_edits=((Change("year", 2024, 2025),),),
    )
    memory.agent.sync("demo")
    # The reviewer checks the requested role, unit, filters and output independently.
    checked = Plan(
        "v1", ("region",), (("year", 2024), ("segment", "small")), "items", "items"
    )
    key = memory.approve(
        REVIEWER,
        db,
        DATA,
        proposal,
        checked,
        OUTPUT,
        evidence="review-1",
        allowed_edits=((Change("year", 2024, 2025),),),
    )
    memory.agent.sync("demo")
    return key


@contextmanager
def warehouse() -> Iterator[tuple[sqlite3.Connection, Handoff, str, Router]]:
    """Build a disposable catalog, an approval and a separate reader."""
    journal, graph = InMemoryJournal(), InMemoryGraph()
    writer = OntologyAgent(journal, graph, policy)
    setup(writer)
    memory = Handoff(writer, {})
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(DDL + "PRAGMA query_only=ON; BEGIN;")
        key = publish(memory, db)
        reader = OntologyAgent(journal, graph, policy)
        stored = memory.records[key].to_json()
        router = Router(policy, Handoff(reader, {key: Reviewed.from_json(stored)}))
        yield db, memory, key, router


def show() -> None:
    print("Offline demo | SQLite sample data | three scripted agent roles")
    with warehouse() as (db, memory, key, router):
        print("Analyst and reviewer agreed on origin region for small sites.")
        first = router.run(READER, db, DATA, OUTPUT, plan=REPORT)
        follow_up = router.run(
            READER,
            db,
            DATA,
            OUTPUT,
            previous=key,
            changes=(Change("year", 2024, 2025),),
        )
        for result in (first, follow_up):
            plan = result.effective_plan
            year = dict(plan.filters)["year"]
            for region, total in result.rows:
                print(f"{year}  {region}  {total} {plan.unit}  {result.route}")
        usage = follow_up.usage
        print(
            f"Follow-up by assistant | {usage.memory_reads} receipt checks, {usage.model_calls} model calls"
        )

        # The reader still has the serialized record. The journal must overrule it.
        memory.withdraw(REVIEWER, key)
        memory.agent.sync("demo")
        try:
            router.run(READER, db, DATA, OUTPUT, previous=key)
        except Clarify as exc:
            if str(exc) != "report unavailable or not current":
                raise
            print("Approval withdrawn | answer withheld")
        else:
            raise RuntimeError("A withdrawn report was reused")
