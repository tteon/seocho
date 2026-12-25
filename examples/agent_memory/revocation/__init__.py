"""Replay a synthetic routing decision after its evidence changes."""

from dataclasses import replace
from datetime import datetime, timezone

from seocho.memory.agent import (
    Access,
    Answer,
    Binding,
    EvidenceSnapshot,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
)
from seocho.ontology import NodeDef, Ontology, P, RelDef

CALLER = Scope("shipping", "dispatcher", "routing", "demo")
QUESTION = "Where should {entity} go?"
ORDER = "order-17"
WITNESSES = (frozenset({"scan", "location"}), frozenset({"signature", "destination"}))
FACTS = ("scan", "location", "signature", "destination")


def initial() -> EvidenceSnapshot:
    return EvidenceSnapshot(
        CALLER, "dispatch", ORDER, "shift-1", "NORTH", frozenset(FACTS), True, False
    )


def answer() -> Answer:
    """Ask SEOCHO for the approved route. The host owns the witness sets."""
    author = replace(CALLER, subject="analyst")
    reviewer = replace(CALLER, subject="reviewer")

    def access(scope: Scope) -> Access:
        if scope not in (author, reviewer, CALLER):
            raise PermissionError("Outside this example")
        return Access(
            "policy-1",
            frozenset({"rules", "observations"}),
            write=scope == author,
            propose=scope == author,
            review=scope == reviewer,
        )

    agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
    schema = Ontology(
        "routing",
        version="1.0.0",
        nodes={
            name: NodeDef(properties={"name": P(str, unique=True)})
            for name in ("Order", "Region")
        },
        relationships={
            "DISPATCH_TO": RelDef(
                source="Order", target="Region", description="Approved region"
            )
        },
    )
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    proposal = agent.ontology.propose(
        author,
        schema,
        (Binding("DISPATCH_TO", "source", (QUESTION,)),),
        source="rules",
        span="review",
        valid_from=start,
    )
    agent.ontology.approve(reviewer, proposal)
    agent.sync(CALLER.workspace_id)
    agent.remember(
        author,
        "DISPATCH_TO",
        "source",
        ORDER,
        "NORTH",
        source="observations",
        span="scan",
        request_id="route-1",
    )
    agent.sync(CALLER.workspace_id)
    return agent.ask(CALLER, QUESTION.format(entity=ORDER))
