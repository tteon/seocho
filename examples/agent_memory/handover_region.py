"""Infer a delivery region from independent scan events in a private fixture."""

import argparse
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from seocho.dashboard.lineage import ReviewGraph
from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryGraph,
    InMemoryJournal,
    MetricRequest,
    MetricResult,
    OntologyAgent,
    Scope,
)
from seocho.memory.agent.types import digest, now
from seocho.ontology import NodeDef, Ontology, P, RelDef

AUTHOR = Scope("parcels", "analyst", "delivery", "demo")
STEWARD = replace(AUTHOR, subject="steward")
QUESTION = "In which region was order {entity} handed to its recipient?"
RULE = "One verified, unrevoked in-person recipient handover locates delivery at the scanner."
ORIGINAL = """
SELECT o.id, p.id, h.id, t.id, c.id, r.id
FROM orders o JOIN parcels p ON o.parcel = p.id
JOIN handovers h ON p.handover = h.id
JOIN sites t ON h.site = t.id
JOIN countries c ON t.country = c.id
JOIN regions r ON c.region = r.id
WHERE o.id = ?
"""
# Keep a missing location visible, even when a second scan has a valid one.
INFER = """
SELECT o.id, s.id, r.id
FROM orders o JOIN scans s ON s.for_order = o.id
LEFT JOIN regions r ON s.device_in = r.id
WHERE o.id = ? AND s.event = 'recipient_handover' AND s.mode = 'in_person'
AND s.verified = 1 AND s.revoked = 0
ORDER BY s.id LIMIT 2
"""


def seed(db: sqlite3.Connection) -> None:
    # The site link is missing from the start. Scans come from a separate log.
    db.executescript("""
    CREATE TABLE orders(id INTEGER PRIMARY KEY, parcel INTEGER);
    CREATE TABLE parcels(id INTEGER PRIMARY KEY, handover INTEGER);
    CREATE TABLE handovers(id INTEGER PRIMARY KEY, site INTEGER);
    CREATE TABLE sites(id INTEGER PRIMARY KEY, country INTEGER);
    CREATE TABLE countries(id INTEGER PRIMARY KEY, region INTEGER);
    CREATE TABLE regions(id INTEGER PRIMARY KEY);
    CREATE TABLE scans(id INTEGER PRIMARY KEY, for_order INTEGER, device_in INTEGER,
                       event TEXT, mode TEXT, verified INTEGER, revoked INTEGER);
    INSERT INTO orders VALUES (7, 11);
    INSERT INTO parcels VALUES (11, 21);
    INSERT INTO handovers VALUES (21, NULL);
    INSERT INTO sites VALUES (31, 41);
    INSERT INTO countries VALUES (41, 52);
    INSERT INTO regions VALUES (51), (52), (53);
    INSERT INTO scans VALUES (81, 7, 51, 'dispatch', 'in_person', 1, 0),
                             (82, 7, 52, 'recipient_handover', 'in_person', 1, 0);
    """)


def grant(scope: Scope) -> Access:
    if scope not in (AUTHOR, STEWARD):
        raise PermissionError("outside the demo")
    return Access(
        "v1",
        frozenset({"terms", "events"}),
        propose=scope == AUTHOR,
        review=scope == STEWARD,
    )


def propose(agent: OntologyAgent) -> str:
    schema = Ontology(
        "parcels",
        version="1.0.0",
        nodes={
            name: NodeDef(properties={"id": P(int, unique=True)})
            for name in ("Order", "Scan", "Region")
        },
        relationships={
            "FOR_ORDER": RelDef(source="Scan", target="Order"),
            "DEVICE_IN": RelDef(source="Scan", target="Region"),
            "DELIVERED_IN": RelDef(source="Order", target="Region", description=RULE),
        },
    )
    route = Binding("DELIVERED_IN", "source", (QUESTION,), digest(RULE, INFER))
    return agent.ontology.propose(
        AUTHOR, schema, (route,), source="terms", span=RULE, valid_from=now()
    )


@dataclass(frozen=True)
class Handover:
    """Host-owned metric. One private connection for exactly one workspace."""

    db: sqlite3.Connection
    pin: str

    def source(self, request: MetricRequest) -> str:
        access = grant(request.scope)
        if (
            request.pin != self.pin
            or request.policy_version != access.version
            or request.relation != "DELIVERED_IN"
            or request.anchor != "source"
            or request.metric != digest(RULE, INFER)
        ):
            raise PermissionError("unreviewed route")
        access.require("terms", "events")
        return "events"

    def evaluate(self, request: MetricRequest) -> MetricResult | None:
        source = self.source(request)
        rows = self.db.execute(INFER, (request.entity,)).fetchall()
        if len(rows) != 1:
            return None
        order, scan, region = rows[0]
        if str(order) != request.entity or region is None:
            return None
        return MetricResult(
            f"Region/{region}",
            source,
            digest(request.metric, order, scan, region),
            f"Order/{order} <- FOR_ORDER - Scan/{scan} - DEVICE_IN -> Region/{region}",
        )

    def current(self, request: MetricRequest, result: MetricResult) -> bool:
        return self.evaluate(request) == result


def review(original: tuple[int, ...] | None, inferred: str | None) -> str:
    """Separate offline comparison. Never fill a rejected proof from the other path."""
    if not inferred or (original and inferred != f"Region/{original[-1]}"):
        return "HOLD"
    return ("AGREEMENT " if original else "INFERRED ") + inferred


def demonstrate(output: Path | None = None) -> None:
    with closing(sqlite3.connect(":memory:")) as db:
        seed(db)
        agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), grant)
        vocab = agent.ontology.approve(STEWARD, propose(agent))
        agent.metrics = Handover(db, vocab.pin)
        question = QUESTION.format(entity=7)
        graph = ReviewGraph(AUTHOR.workspace_id, "handover")
        graph.node("order", "question", question)
        for case, change in (
            ("Missing site", ""),
            ("Restored site", "UPDATE handovers SET site = 31"),
            ("Disagreement", "UPDATE scans SET device_in = 53 WHERE id = 82"),
            ("Withdrawn", "UPDATE scans SET revoked = 1 WHERE id = 82"),
        ):
            if change:
                db.execute(change)
            original = db.execute(ORIGINAL, (7,)).fetchone()
            answer = agent.ask(AUTHOR, question)
            proof = answer.receipt.usage.evidence_refs[-1] if answer.receipt else "HOLD"
            decision = review(original, answer.value)
            print(case, original, proof, "review", decision)
            graph.node(case, "review", f"{case} - {decision}", RULE)
            for name, detail, sql in (
                ("site", str(original), ORIGINAL),
                ("scan", proof, INFER),
            ):
                key = case + "-" + name
                graph.node(key, name, case + " / " + name, detail + "\n" + sql)
                graph.link("order", key, name)
                graph.link(key, case, "compare")
        if output:
            graph.write(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path)
    demonstrate(parser.parse_args().graph)
