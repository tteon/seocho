"""Review a business role, then shorten its lookup in a private SQLite fixture."""

import argparse
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from seocho.dashboard.lineage import ReviewGraph
from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
    Vocabulary,
)
from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.semantic_layer.inference import Entity, Program
from seocho.semantic_layer.role_sql import Catalog, Edge, Field
from seocho.semantic_layer.verified_sql import (
    Bound,
    Dataset,
    Plan,
    Value,
    compile_plan,
    _execute,
)

AUTHOR = Scope("shop", "analyst", "orders", "demo")
REVIEWER = replace(AUTHOR, subject="steward")
AS_OF = datetime(2026, 1, 1, tzinfo=timezone.utc)
ROLES = ("BUYER_REGION", "DELIVERY_REGION")
MODEL = Program(
    "orders",
    {
        t: Entity(label, "id", "INTEGER")
        for t, label in [
            ("orders", "Order"),
            ("parties", "Party"),
            ("offices", "Office"),
            ("cities", "City"),
            ("countries", "Country"),
            ("regions", "Region"),
        ]
    },
    {
        "buyer": Edge("orders", "buyer", "parties", "id"),
        "recipient": Edge("orders", "recipient", "parties", "id"),
        "office": Edge("parties", "office", "offices", "id"),
        "city": Edge("offices", "city", "cities", "id"),
        "country": Edge("cities", "country", "countries", "id"),
        "region": Edge("countries", "region", "regions", "id"),
    },
    {
        "office_country": ("city", "country"),
        "party_country": ("office", "office_country"),
        "buyer_country": ("buyer", "party_country"),
        "recipient_country": ("recipient", "party_country"),
        "BUYER_REGION": ("buyer_country", "region"),
        "DELIVERY_REGION": ("recipient_country", "region"),
    },
)


def grant(scope: Scope) -> Access:
    if scope not in (AUTHOR, REVIEWER):
        raise PermissionError("outside the example")
    return Access(
        "v1",
        frozenset({"terms", "sales"}),
        propose=scope == AUTHOR,
        review=scope == REVIEWER,
    )


def propose(agent: OntologyAgent, *, corrected: bool) -> str:
    terms = ("book market", "service market")
    if not corrected:
        terms = terms[::-1]
    bindings = tuple(
        Binding(
            role, "source", (term + " for order {entity}",), MODEL.resolve(role).metric
        )
        for role, term in zip(ROLES, terms, strict=True)
    )
    schema = Ontology(
        "shop",
        version="2.0.0" if corrected else "1.0.0",
        nodes={
            k: NodeDef(properties={"id": P(int, unique=True)})
            for k in ("Order", "Region")
        },
        relationships={
            role: RelDef(source="Order", target="Region", aliases=[term])
            for role, term in zip(ROLES, terms, strict=True)
        },
    )
    return agent.ontology.propose(
        AUTHOR,
        schema,
        bindings,
        source="terms",
        span="market definitions",
        valid_from=AS_OF,
    )


def seed(db: sqlite3.Connection) -> None:
    db.executescript("""
    CREATE TABLE orders(id INTEGER PRIMARY KEY, buyer INTEGER, recipient INTEGER);
    CREATE TABLE parties(id INTEGER PRIMARY KEY, office INTEGER);
    CREATE TABLE offices(id INTEGER PRIMARY KEY, city INTEGER);
    CREATE TABLE cities(id INTEGER PRIMARY KEY, country INTEGER);
    CREATE TABLE countries(id INTEGER PRIMARY KEY, region INTEGER);
    CREATE TABLE regions(id INTEGER PRIMARY KEY);
    INSERT INTO orders VALUES (7, 11, 12);
    INSERT INTO parties VALUES (11, 21), (12, 22);
    INSERT INTO offices VALUES (21, 31), (22, 32);
    INSERT INTO cities VALUES (31, 41), (32, 42);
    INSERT INTO countries VALUES (41, 51), (42, 52), (43, 51);
    INSERT INTO regions VALUES (51), (52);
    """)


@contextmanager
def snapshot(db: sqlite3.Connection) -> Iterator[None]:
    if db.in_transaction:
        raise ValueError("commit fixture edits first")
    db.execute("PRAGMA query_only=ON")
    try:
        db.execute("BEGIN")
        yield
    finally:
        db.rollback()
        db.execute("PRAGMA query_only=OFF")


def compile_route(
    db: sqlite3.Connection, binding: Binding, pin: str, order_id: int, short: bool
) -> Bound:
    path = MODEL.resolve(binding.relation)
    if path.metric != binding.metric or binding.relation not in ROLES:
        raise ValueError("route changed since approval")
    table = binding.relation + "_proof" if short else MODEL.root
    fields = {"origin": Field(table, "id", (), "INTEGER", "sales")}
    if short:
        edges = {
            "derived": Edge(table, "country", "countries", "id"),
            "region": MODEL.edges["region"],
        }
        for name in ("party", "office", "city"):
            fields[name] = Field(table, name, (), "INTEGER", "sales")
        fields["country"] = Field("countries", "id", ("derived",), "INTEGER", "sales")
        fields["region"] = Field(
            "regions", "id", ("derived", "region"), "INTEGER", "sales"
        )
    else:
        edges = {s.role: s.edge for s in path.steps}
        for i, step in enumerate(path.steps, 1):
            fields[step.target.label.lower()] = replace(
                path, steps=path.steps[:i]
            ).field("sales")
    catalog = Catalog(pin, edges, fields, {})
    plan = Plan(pin, tuple(fields), (("origin", order_id),))
    return compile_plan(
        db,
        Dataset(AUTHOR.workspace_id, "sales", table, "id", catalog),
        plan,
        tuple((name, "INTEGER") for name in fields),
    )


@dataclass(frozen=True)
class Result:
    role: str
    path: tuple[str, ...]
    proof: tuple[Value, ...]
    sql: str


class Demo:
    """One private connection, one thread. Any write invalidates both projections."""

    def __init__(self) -> None:
        self.db = sqlite3.connect(":memory:")
        seed(self.db)
        self.agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), grant)
        self.agent.ontology.approve(REVIEWER, propose(self.agent, corrected=False))
        self.built: tuple[str, int, int] | None = None

    def close(self) -> None:
        self.db.close()

    def approved(self, scope: Scope) -> Vocabulary:
        grant(scope).require("terms", "sales")
        vocab = self.agent.ontology.recall(scope, valid_at=AS_OF)
        if not vocab:
            raise PermissionError("no approved vocabulary")
        return vocab

    def stamp(self, vocab: Vocabulary) -> tuple[str, int, int]:
        return (
            vocab.pin,
            self.db.total_changes,
            self.db.execute("PRAGMA schema_version").fetchone()[0],
        )

    def refresh(self) -> None:
        vocab = self.approved(REVIEWER)
        # Stage all witnesses before replacing either role. The compiler checks
        # single-column primary keys and _execute rejects incomplete proofs.
        staged = {}
        with snapshot(self.db):
            ids = [r[0] for r in self.db.execute("SELECT id FROM orders")]
            for binding in vocab.routes:
                rows = []
                for key in ids:
                    plan = compile_route(self.db, binding, vocab.pin, key, False)
                    (proof,) = _execute(self.db, plan, limit=1)
                    rows.append(proof[:-1])
                staged[binding.relation] = rows
        with self.db:
            self.db.execute("BEGIN")
            for role in ROLES:
                table = role + "_proof"
                self.db.execute(f"DROP TABLE IF EXISTS {table}")
                self.db.execute(
                    f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, party INTEGER, office INTEGER, city INTEGER, country INTEGER)"
                )
                self.db.executemany(
                    f"INSERT INTO {table} VALUES (?,?,?,?,?)", staged[role]
                )
        self.built = self.stamp(vocab)

    def ask(self, scope: Scope, question: str) -> Result:
        vocab = self.approved(scope)
        match = vocab.parse(question)
        if not match:
            raise ValueError("ask which market")
        binding, key = match
        if (
            not key.isascii()
            or not key.isdecimal()
            or not 0 <= int(key) <= 2**63 - 1
            or str(int(key)) != key
        ):
            raise ValueError("expected a canonical order ID")
        with snapshot(self.db):
            short = self.built == self.stamp(vocab)
            plan = compile_route(self.db, binding, vocab.pin, int(key), short)
            (proof,) = _execute(self.db, plan, limit=1)
            return Result(binding.relation, plan.paths[-1], proof, plan.sql)


def demonstrate(output: Path | None = None) -> None:
    with closing(Demo()) as demo:
        question = "book market for order 7"
        token = propose(demo.agent, corrected=True)
        previous = demo.ask(AUTHOR, question)
        demo.agent.ontology.approve(REVIEWER, token)
        full = demo.ask(AUTHOR, question)
        demo.refresh()
        short = demo.ask(AUTHOR, question)
        if full.proof != short.proof:
            raise ValueError("evidence changed")
        if (len(full.path), len(short.path)) != (5, 2):
            raise ValueError(
                "expected the reviewed five-join path and two-join projection"
            )
        for label, result in [
            ("Pending", previous),
            ("Approved", full),
            ("Projected", short),
        ]:
            print(label, result.role, len(result.path), "joins", result.proof)
        if output:
            graph = ReviewGraph(AUTHOR.workspace_id, "market")
            graph.node("request", "question", question)
            graph.node("role", "approved", full.role, demo.approved(AUTHOR).identity)
            graph.node("previous", "before review", previous.role, str(previous.proof))
            graph.link("request", "previous", "prior definition")
            graph.link("request", "role", "binds")
            for key, result in [("original", full), ("projected", short)]:
                last = "role"
                for i, rel in enumerate(result.path):
                    name = f"{key}-{i}"
                    graph.node(name, key, rel)
                    graph.link(last, name, "lookup")
                    last = name
                graph.node(
                    key,
                    "proof",
                    f"{len(result.path)} joins",
                    f"{result.proof}\n{result.sql}",
                )
                graph.link(last, key, "returns")
            graph.write(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--graph", type=Path)
    demonstrate(parser.parse_args().graph)
