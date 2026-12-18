"""Ontology definitions, temporal claims, graph proof and private work."""

from dataclasses import replace
from datetime import datetime, timezone

from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryJournal,
    InMemoryGraph,
    OntologyAgent,
    Scope,
)

ALICE = Scope("alpha", "alice", "analyst", "one")
ADMIN = replace(ALICE, subject="admin")
BOB = replace(ALICE, subject="bob")
GRANT = Access(
    "policy-1",
    frozenset({"charter", "directory", "board", "ao"}),
    write=True,
    propose=True,
)
ROUTES = (Binding("CEO_OF", "target", ("Who leads {entity}?", "{entity} 대표는?")),)
Q = "Who leads Acme?"
JAN = datetime(2026, 1, 1, tzinfo=timezone.utc)
FEB = JAN.replace(month=2)


def vocabulary(
    version: str = "1.0.0", description: str = "Registered executive"
) -> Ontology:
    return Ontology(
        "org",
        version=version,
        nodes={
            "Person": NodeDef(properties={"name": P(str, unique=True)}),
            "Company": NodeDef(
                description="Business",
                aliases=["기업"],
                properties={"name": P(str, unique=True)},
            ),
        },
        relationships={
            "CEO_OF": RelDef(
                source="Person",
                target="Company",
                description=description,
                aliases=["대표", "CEO"],
                properties={"stake": P(float, value_range=(0, 1), aliases=["share"])},
            ),
            "FOUNDED": RelDef(
                source="Person", target="Company", description="Established"
            ),
        },
    )


def access(scope: Scope) -> Access:
    return replace(GRANT, review=scope.subject == "admin")


def main() -> None:
    a = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
    token = a.ontology.propose(
        ALICE, vocabulary(), ROUTES, source="charter", span="section 1", valid_from=JAN
    )
    a.ontology.approve(ADMIN, token)
    fact = a.remember(
        ALICE,
        "CEO_OF",
        "target",
        "Acme",
        "Alex",
        source="directory",
        span="row 1",
        request_id="new",
        valid_from=JAN,
    )
    a.sync("alpha")
    update = a.ontology.teach(
        ALICE,
        "CEO_OF",
        description="Acting head",
        anchor="target",
        source="board",
        span="p4",
        version="2.0.0",
        valid_from=FEB,
    )
    print("Before review", a.ask(BOB, Q).value)
    a.ontology.approve(ADMIN, update)
    print("After definition change", a.ask(BOB, Q).status)
    print("Previously known", a.ask(BOB, Q, known_at=fact.sequence).value)
    a.revalidate(
        ADMIN,
        "CEO_OF",
        "target",
        "Acme",
        fact.revision,
        source="board",
        span="p5",
        request_id="check",
        valid_from=FEB,
    )
    a.sync("alpha")
    print("After review", a.ask(BOB, Q).value)


if __name__ == "__main__":
    main()
