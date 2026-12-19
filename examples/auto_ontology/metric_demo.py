"""Bind one host-reviewed metric to a question in a disposable workspace."""

from collections.abc import Callable
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from seocho.memory.agent import (
    Access,
    Answer,
    Binding,
    InMemoryGraph,
    InMemoryJournal,
    MetricRequest,
    OntologyAgent,
    Scope,
)
from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho_ao_memory import AutoOntologyMetrics, Definition

AUTHOR = Scope("demo", "analyst", "author", "reports")
REVIEWER = Scope("demo", "auditor", "reviewer", "reports")
READER = Scope("demo", "assistant", "reader", "reports")


def policy(scope: Scope) -> Access:
    if scope not in (AUTHOR, REVIEWER, READER):
        raise PermissionError("Unknown caller")
    return Access(
        "v1",
        frozenset({"catalog", "sales"}),
        propose=scope == AUTHOR,
        review=scope == REVIEWER,
    )


def ask(connect: Callable[[Scope], Any], attribute: Any) -> Answer:
    """Only trusted host code may supply the scoped connection and metadata."""
    definitions: dict[str, Definition] = {}

    def resolve(request: MetricRequest) -> Definition:
        if request.scope != READER or request.metric not in definitions:
            raise PermissionError("Unknown metric or reader")
        return definitions[request.metric]

    metrics = AutoOntologyMetrics("sales", resolve, connect)
    agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), policy, metrics=metrics)
    schema = Ontology(
        "shop",
        version="1.0.0",
        nodes={
            name: NodeDef(properties={"name": P(str, unique=True)})
            for name in ("Order", "Customer")
        },
        relationships={"BOUGHT_BY": RelDef(source="Order", target="Customer")},
    )
    rule = Binding("BOUGHT_BY", "target", ("Revenue for buyer {entity}?",), "revenue")
    proposal = agent.ontology.propose(
        AUTHOR,
        schema,
        (rule,),
        source="catalog",
        span="buyer definition",
        valid_from=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    approved = agent.ontology.approve(REVIEWER, proposal)
    # In a host, load the reviewed mapping for this exact pin from its catalog.
    definitions["revenue"] = Definition(
        workspace="demo",
        source="sales",
        revision="catalog-1",
        pin=approved.pin,
        relation="BOUGHT_BY",
        anchor="target",
        view="demo_sales",
        key="buyer",
        term=SimpleNamespace(id="orders"),
        attribute=attribute,
    )
    return agent.ask(READER, "Revenue for buyer Acme?")


if __name__ == "__main__":
    import os

    import psycopg

    # Synthetic metadata with the fields used from AO's SqlAttribute API.
    attribute = SimpleNamespace(
        id="revenue",
        term_id="orders",
        certified=True,
        review_status="current",
        expression="SUM(amount)",
    )
    result = ask(lambda _: psycopg.connect(os.environ["SEOCHO_DEMO_DSN"]), attribute)
    print(result.status, result.value)
