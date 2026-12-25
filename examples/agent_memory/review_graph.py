"""Local, synthetic graph review. Run as a module from the source checkout."""

import argparse
from contextlib import closing
import json
import sqlite3
from pathlib import Path

from seocho.agent.exchange import AgentExchange
from seocho.query.contracts import CypherPlan
from seocho.query.cypher_validator import CypherQueryValidator
from seocho.dashboard.lineage import ReviewGraph
from seocho.memory.agent import InMemoryGraph, InMemoryJournal, OntologyAgent

from .ontology_demo import ADMIN, ALICE, JAN, Q, ROUTES, access, vocabulary

SQL = {
    "Founder": "SELECT founder FROM companies WHERE company = ?",
    "Chief executive": "SELECT chief_executive FROM companies WHERE company = ?",
}
CYPHER = {
    role: f"MATCH (p:Person)-[:{rel}]->(c:Company {{name: $company}}) RETURN p.name LIMIT 1"
    for role, rel in (("Founder", "FOUNDED"), ("Chief executive", "CEO_OF"))
}


def build() -> ReviewGraph:
    agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
    proposal = agent.ontology.propose(
        ALICE, vocabulary(), ROUTES, source="charter", span="section 1", valid_from=JAN
    )
    agent.ontology.approve(ADMIN, proposal)
    agent.remember(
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
    agent.sync(ALICE.workspace_id)
    answer = agent.ask(ALICE, Q, valid_at=JAN)
    if not answer.receipt:
        raise RuntimeError("Memory evidence unavailable")
    g = ReviewGraph(ALICE.workspace_id, "example")
    g.memory("proof", answer)
    g.node("question", "request", Q)
    g.link("question", "proof", "lookup")
    g.node("intent", "ontology", answer.receipt.intent_id)
    g.link("proof", "intent", "resolved relation")
    for who, to, action in [
        ("Planner", "SQL analyst", "delegate"),
        ("Planner", "Graph analyst", "delegate"),
        ("SQL analyst", "Reviewer", "submit"),
        ("Graph analyst", "Reviewer", "submit"),
        ("Reviewer", "Planner", "request revision"),
    ]:
        g.exchange(
            AgentExchange(who + to, ALICE.workspace_id, "example", who, to, action)
        )
    g.link("intent", "agent:Planner", "grounds")
    for key, language, plans, actor in [
        ("sql", "SQL", SQL, "SQL analyst"),
        ("graph", "Cypher", CYPHER, "Graph analyst"),
    ]:
        g.query(key, language, plans, "Founder", pin=answer.receipt.ontology_version)
        g.link("agent:" + actor, key, "proposes")
        g.link(key, "agent:Reviewer", "review")
    return g


def replay(g: ReviewGraph, draft: dict) -> str:
    """Reproduce only the pre-registered synthetic plan. No persistent writes."""
    node, choice, _note = g.review(draft)
    if node == "graph":
        plan = CypherPlan(
            "neo4j", CYPHER[choice], {"company": "Acme"}, "review", "Acme"
        )
        check = CypherQueryValidator().validate(
            plan,
            dict(
                allowed_labels=["Company", "Person"],
                allowed_relationship_types=["CEO_OF"],
                max_result_rows=1,
            ),
        )
        if not check["ok"]:
            raise ValueError("Plan does not follow the reviewed CEO_OF role")
        return "Validated preview only: " + plan.query
    if node != "sql":
        raise ValueError("unexpected plan")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE companies(company, founder, chief_executive)")
        db.execute("INSERT INTO companies VALUES ('Acme','Morgan','Alex')")

        def run(label: str) -> str:
            return db.execute(SQL[label], ("Acme",)).fetchone()[0]

        return f"Before: {run('Founder')} | Proposed: {run(choice)}"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--replay", action="store_true")
    args = parser.parse_args()
    graph = build()
    if args.replay:
        print(replay(graph, json.loads(args.file.read_text(encoding="utf-8"))))
    else:
        graph.write(args.file)
