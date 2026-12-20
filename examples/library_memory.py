"""A second agent checks who curates a collection. Offline and deterministic."""

from datetime import datetime, timezone
from seocho import NodeDef, Ontology, P, RelDef
from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
)

JAN = datetime(2026, 1, 1, tzinfo=timezone.utc)
FEB = JAN.replace(month=2)
schema = Ontology(
    "library",
    version="1.0.0",
    nodes={
        k: NodeDef(properties={"name": P(str, unique=True)})
        for k in ("Person", "Collection")
    },
    relationships={
        "CURATES": RelDef(
            source="Person", target="Collection", description="Lead curator"
        )
    },
)
editor = Scope("local", "editor", "catalog", "one")
reviewer = Scope("local", "reviewer", "policy", "two")
reader = Scope("local", "reader", "reference", "three")


def access(scope):
    return Access(
        "v1",
        frozenset({"charter", "desk"}),
        write=scope == editor,
        propose=scope == editor,
        review=scope == reviewer,
    )


agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
routes = (Binding("CURATES", "target", ("Who curates {entity}?",)),)
draft = agent.ontology.propose(
    editor, schema, routes, source="charter", span="section 3", valid_from=JAN
)
agent.ontology.approve(reviewer, draft)
first = agent.remember(
    editor,
    "CURATES",
    "target",
    "Maps",
    "Lee",
    source="desk",
    span="record 1",
    request_id="r1",
    valid_from=JAN,
)
question = "Who curates Maps?"


def show(stage, expected_status, expected_value=None, **kw):
    answer = agent.ask(reader, question, valid_at=FEB, **kw)
    assert answer.status == expected_status
    if expected_value is not None:
        assert answer.value == expected_value
    print(stage, answer.status, answer.value or "withheld")


agent.sync("local")
show("original", "supported", "Lee")
agent.remember(
    editor,
    "CURATES",
    "target",
    "Maps",
    "Kim",
    source="desk",
    span="record 2",
    request_id="r2",
    valid_from=FEB,
    replaces=(first.revision,),
)
show("before-sync", "stale")
agent.sync("local")
show("after-sync", "supported", "Kim")
show("previously-known", "supported", "Lee", known_at=first.sequence)
