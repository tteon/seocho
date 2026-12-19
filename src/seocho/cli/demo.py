"""One agent defines revenue by buyer region. Another checks it. A third reuses it."""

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
    "shop",
    "sales",
    "id",
    Catalog(
        "v1",
        {r: Edge("sales", r, "customers", "id") for r in ("buyer", "seller")},
        {
            "region": Field("customers", "region", ("buyer",), "TEXT", "directory"),
            "seller_region": Field(
                "customers", "region", ("seller",), "TEXT", "directory"
            ),
            "segment": Field("customers", "segment", ("buyer",), "TEXT", "directory"),
            "year": Field("sales", "year", (), "INTEGER", "calendar"),
        },
        {"revenue": Sum("sales", "id", "amount", "USD", "ledger")},
    ),
)
REPORT = Plan(
    "v1", ("region",), (("year", 2024), ("segment", "small")), "revenue", "USD"
)
OUTPUT = (("region", "TEXT"), ("revenue", "INTEGER"))
DDL = """
CREATE TABLE customers(id INTEGER PRIMARY KEY, region TEXT, segment TEXT);
CREATE TABLE sales(id INTEGER PRIMARY KEY, buyer INTEGER, seller INTEGER,
                   year INTEGER, amount INTEGER);
INSERT INTO customers VALUES(1,'east','small'),(2,'west','large');
INSERT INTO sales VALUES(1,1,2,2024,100),(2,1,2,2024,100),(3,2,1,2024,90),
                        (4,1,2,2025,30),(5,2,1,2025,50);
"""


def policy(scope: Scope) -> Access:
    if scope not in (AUTHOR, REVIEWER, READER):
        raise PermissionError("unrecognized caller")
    sources = {"reports", "shop", "directory", "calendar", "ledger"}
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
        "v1", ("region",), (("year", 2024), ("segment", "small")), "revenue", "USD"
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
def shop() -> Iterator[tuple[sqlite3.Connection, Handoff, str, Router]]:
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
    with shop() as (db, memory, key, router):
        print("Analyst and reviewer agreed on buyer region for small accounts.")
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
