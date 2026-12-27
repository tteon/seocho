"""One fact can match several historical versions of a customer."""

import sqlite3
from contextlib import nullcontext
from dataclasses import asdict, replace

import pytest

from seocho.memory.agent import MetricRequest, Scope
from seocho.semantic_layer.role_sql import (
    Catalog,
    Clarify,
    Edge,
    Field,
    GroupSum,
    RoleMetric,
    Sum,
    compile_sum,
)


def test_role_join_and_rejection() -> None:
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE customers(customer_id TEXT NOT NULL, version INTEGER,region TEXT,segment TEXT);
    CREATE TABLE orders(order_id TEXT PRIMARY KEY,customer_id TEXT,amount INTEGER);
    CREATE TABLE labels(code TEXT PRIMARY KEY);
    """)
    db.executescript("""
    INSERT INTO customers VALUES ('a',1,'EAST','SMB'),('a',2,'EAST','SMB'),
    ('b',1,'EAST','SMB'),('b',2,'WEST','ENTERPRISE');
    INSERT INTO orders VALUES ('1','a',100), ('2','a',100),('3','b',50);
    """)
    db.execute(
        "INSERT INTO labels SELECT region FROM customers UNION SELECT segment FROM customers"
    )
    db.execute("PRAGMA query_only=ON")
    cat = Catalog(
        "demo-v1",
        {
            "buyer": Edge("orders", "customer_id", "customers", "customer_id"),
            "region": Edge("customers", "region", "labels", "code"),
            "segment": Edge("customers", "segment", "labels", "code"),
        },
        {
            role: Field("labels", "code", ("buyer", role), "TEXT", "demo-roles")
            for role in ("region", "segment")
        },
        {
            "revenue": Sum(
                "orders", "order_id", "amount", "fixture_amount", "history-model"
            )
        },
    )
    plan = GroupSum("demo-v1", "revenue", "fixture_amount", "region", "segment", "SMB")
    compiled = compile_sum(db, cat, plan)
    sql, args, deps = compiled.sql, compiled.args, compiled.paths

    def run(stmt, params=args):
        return db.execute(stmt, params).fetchall()

    assert sql.count("AS a1 ") == 1 and len(deps) == 3 and "SMB" not in sql
    assert compile_sum(db, cat, plan) == compiled
    assert run(sql) == [("EAST", 250)]
    split = replace(
        cat,
        edges={**cat.edges, "other_buyer": cat.edges["buyer"]},
        fields={
            **cat.fields,
            "segment": replace(cat.fields["segment"], role=("other_buyer", "segment")),
        },
    )
    other = compile_sum(db, split, plan).sql
    naive = sql.replace("SELECT DISTINCT", "SELECT")
    assert run(other) == [("EAST", 250), ("WEST", 50)]
    assert run(naive) == [("EAST", 450)]
    distinct_amount = sql.replace("SUM(amount)", "SUM(DISTINCT amount)")
    assert run(distinct_amount) == [("EAST", 150)]
    assert run(sql, ("SMB' OR 1=1 --",)) == []
    checks = [
        (cat, replace(plan, **patch))
        for patch in [
            {"version": "old"},
            {"unit": "USD"},
            {"value": 1},
            {"dimension": "labels.code"},
            {"metric": "custom_sql"},
        ]
    ]
    for change in [
        dict(role=()),
        dict(role=("segment",)),
        dict(kind="INTEGER"),
        dict(column="missing"),
        dict(evidence=""),
    ]:
        checks.append(
            (
                replace(
                    cat,
                    fields={
                        **cat.fields,
                        "region": replace(cat.fields["region"], **change),
                    },
                ),
                plan,
            )
        )
    checks.append(
        (
            replace(
                cat, sums={"revenue": replace(cat.sums["revenue"], key="customer_id")}
            ),
            plan,
        )
    )
    for catalog, request in checks:
        with pytest.raises(Clarify):
            compile_sum(db, catalog, request)
    assert GroupSum.from_mapping(asdict(plan)) == plan
    for change in ({"sql": "SELECT 1"}, {"value": True}, {"version": None}):
        with pytest.raises(Clarify):
            GroupSum.from_mapping({**asdict(plan), **change})
    req = MetricRequest(
        Scope("one", "s", "agent", "session"),
        "revenue",
        "ORDERED",
        "source",
        "SMB",
        "pin",
        "policy",
    )
    plugin = RoleMetric(
        cat,
        "revenue",
        "region",
        "segment",
        "one",
        "ORDERED",
        "source",
        "pin",
        "orders",
        lambda r: nullcontext((db, "r1")),
        lambda r: "r1",
    )
    answer = plugin.evaluate(req)
    assert answer and answer.value == '[["EAST",250]]' and plugin.current(req, answer)
    assert not replace(plugin, latest=lambda r: "r2").current(req, answer)
    for denied in (
        replace(req, pin="stale"),
        replace(req, scope=replace(req.scope, workspace_id="two")),
        replace(req, anchor="target"),
    ):
        with pytest.raises(PermissionError):
            plugin.evaluate(denied)
    exercise_agent(plugin, req.scope)
    db.execute("PRAGMA query_only=OFF")
    assert plugin.evaluate(req) is None
    db.execute("INSERT INTO orders VALUES(NULL,'a',10)")
    with pytest.raises(Clarify, match="null grain"):
        compile_sum(db, cat, plan)
    db.close()


def exercise_agent(plugin: RoleMetric, scope: Scope) -> None:
    from datetime import datetime, timezone

    from seocho.memory.agent import (
        Access,
        Binding,
        InMemoryGraph,
        InMemoryJournal,
        OntologyAgent,
    )
    from seocho.ontology import NodeDef, Ontology, P, RelDef

    grant = Access("p", frozenset({"orders", "schema"}), propose=True)
    a = OntologyAgent(
        InMemoryJournal(),
        InMemoryGraph(),
        lambda s: replace(grant, review=s.subject == "admin"),
    )
    schema = Ontology(
        "sales",
        version="1.0.0",
        nodes={
            "Customer": NodeDef(properties={"name": P(str, unique=True)}),
            "Order": NodeDef(properties={"name": P(str, unique=True)}),
        },
        relationships={"ORDERED": RelDef(source="Customer", target="Order")},
    )
    route = Binding(
        "ORDERED", "source", ("Revenue by region for {entity}?",), "revenue"
    )
    proposal = a.ontology.propose(
        scope,
        schema,
        (route,),
        source="schema",
        span="routes",
        valid_from=datetime(2025, 1, 1, tzinfo=timezone.utc),
    )
    vocab = a.ontology.approve(replace(scope, subject="admin"), proposal)
    a.metrics = replace(plugin, pin=vocab.pin)
    question = "Revenue by region for SMB?"
    assert a.ask(scope, question).value == '[["EAST",250]]'
    grant = replace(grant, sources=frozenset({"schema"}))
    assert a.ask(scope, question).status == "unsupported"


@pytest.mark.parametrize(
    ("collation", "second_id"),
    [("BINARY", "S1"), ("NOCASE", "S1"), ("RTRIM", "s1 ")],
)
def test_distinct_orders_survive_column_collation(
    collation: str, second_id: str
) -> None:
    db = sqlite3.connect(":memory:")
    try:
        db.executescript(f"""
            CREATE TABLE orders(
                id TEXT COLLATE {collation}, buyer INTEGER, amount INTEGER,
                PRIMARY KEY (id COLLATE BINARY)
            );
            CREATE TABLE customers(id INTEGER, region TEXT COLLATE NOCASE, segment TEXT);
            INSERT INTO customers VALUES (1,'North','SMB'), (1,'North','SMB'),
                                         (2,'north','SMB'), (2,'north','SMB');
        """)
        db.executemany(
            "INSERT INTO orders VALUES (?, ?, 12)", [("s1", 1), (second_id, 2)]
        )
        catalog = Catalog(
            "v1",
            {"buyer": Edge("orders", "buyer", "customers", "id")},
            {
                name: Field("customers", name, ("buyer",), "TEXT", "customer-history")
                for name in ("region", "segment")
            },
            {"total": Sum("orders", "id", "amount", "USD", "book")},
        )
        plan = GroupSum("v1", "total", "USD", "region", "segment", "SMB")
        compiled = compile_sum(db, catalog, plan)
        rows = db.execute(compiled.sql, compiled.args).fetchall()
        # Keep both order IDs, collapse repeated versions and group regions as declared.
        assert [(region.lower(), total) for region, total in rows] == [("north", 24)]
    finally:
        db.close()
