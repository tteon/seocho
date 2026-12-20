"""Offline demo. A requester's home office can differ from a ticket's assigned office."""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager

from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryGraph,
    InMemoryJournal,
    MetricRequest,
    OntologyAgent,
    Scope,
)
from seocho.memory.agent.types import now
from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.semantic_layer.inference import Entity, InferenceMetric, Program
from seocho.semantic_layer.path_audit import audit_paths, find_alternatives
from seocho.semantic_layer.role_sql import Edge


def main() -> None:
    program = Program(
        "tickets",
        {
            "tickets": Entity("Ticket", "id", "INTEGER"),
            "people": Entity("Person", "id", "INTEGER"),
            "offices": Entity("Office", "id", "TEXT"),
        },
        {
            "OPENED_BY": Edge("tickets", "person", "people", "id"),
            "BASED_IN": Edge("people", "office", "offices", "id"),
            "ASSIGNED_TO": Edge("tickets", "assigned", "offices", "id"),
        },
        {"REQUESTER_OFFICE": ("OPENED_BY", "BASED_IN")},
    )
    schema = Ontology(
        "helpdesk",
        version="1.0.0",
        nodes={
            e.label: NodeDef(properties={"name": P(str, unique=True)})
            for e in program.entities.values()
        },
        relationships={
            "OPENED_BY": RelDef(
                source="Ticket", target="Person", cardinality="MANY_TO_ONE"
            ),
            "BASED_IN": RelDef(
                source="Person", target="Office", cardinality="MANY_TO_ONE"
            ),
            "ASSIGNED_TO": RelDef(
                source="Ticket", target="Office", cardinality="MANY_TO_ONE"
            ),
            "REQUESTER_OFFICE": RelDef(
                source="Ticket", target="Office", cardinality="MANY_TO_ONE"
            ),
        },
    )
    author, reviewer, reader = (
        Scope("demo", role, role, "session")
        for role in ("author", "reviewer", "reader")
    )

    def policy(scope: Scope) -> Access:
        if scope not in (author, reviewer, reader):
            raise PermissionError
        return Access(
            "1",
            frozenset({"model", "support"}),
            write=scope != reader,
            propose=scope == author,
            review=scope == reviewer,
        )

    journal = InMemoryJournal()
    graph = InMemoryGraph()
    memory = OntologyAgent(journal, graph, policy).ontology
    relation = "REQUESTER_OFFICE"
    question = "Requester office for ticket {entity}?"
    definition = program.resolve(relation)
    draft = memory.propose(
        author,
        schema,
        (Binding(relation, "source", (question,), definition.metric),),
        source="model",
        span="helpdesk-v1",
        valid_from=now(),
    )
    vocabulary = memory.approve(reviewer, draft)
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
            CREATE TABLE offices(id TEXT PRIMARY KEY);
            CREATE TABLE people(id INTEGER PRIMARY KEY, office TEXT REFERENCES offices);
            CREATE TABLE tickets(id INTEGER PRIMARY KEY, person INTEGER REFERENCES people,
                                 assigned TEXT REFERENCES offices);
            INSERT INTO offices VALUES ('East'), ('West');
            INSERT INTO people VALUES (14, 'East');
            INSERT INTO tickets VALUES (5, 14, 'West');
            PRAGMA query_only=ON;
        """)

        @contextmanager
        def snapshot(
            req: MetricRequest,
        ) -> Iterator[tuple[sqlite3.Connection, Program]]:
            policy(req.scope).require("model", "support")
            db.execute("BEGIN")
            try:
                yield db, program
            finally:
                db.rollback()

        metric = InferenceMetric(
            "demo",
            "helpdesk",
            "support",
            vocabulary.pin,
            vocabulary.routes,
            policy,
            snapshot,
        )
        agent = OntologyAgent(journal, graph, policy, metric)
        answer = agent.ask(reader, question.format(entity=5))
        assert answer.receipt and answer.value == "Office/East"
        print(answer.value, answer.receipt.usage.evidence_refs[-1])

        # Offline reviewer inspects a separately authorized slice.
        policy(reviewer).require("support")
        facts = db.execute("""
           SELECT id, 'ASSIGNED_TO', assigned FROM tickets
           UNION ALL SELECT id, 'OPENED_BY', person FROM tickets
           UNION ALL SELECT id, 'BASED_IN', office FROM people
        """).fetchall()
        candidates = find_alternatives(program, facts, entity=5, observed="ASSIGNED_TO")
        print("Alternative paths", candidates)
        check = audit_paths(
            program, facts, entity=5, observed="ASSIGNED_TO", proposed=relation
        )
        assert check.status == "counterexample"
        print(check.status, check.observed, check.proposed)


if __name__ == "__main__":
    main()
