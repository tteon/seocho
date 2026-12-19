"""Independent host output contracts and scoped, reviewed follow-ups."""

import sqlite3
from collections.abc import Iterator
from dataclasses import replace

import pytest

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
from seocho.semantic_layer.sql_router import (
    Budget,
    Completion,
    Menu,
    Router,
    Selector,
    Usage,
)
from seocho.semantic_layer.verified_sql import (
    Change,
    Dataset,
    Plan,
    _execute,
    compile_plan,
    revise,
)


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE sales(id INTEGER PRIMARY KEY, buyer INTEGER, seller INTEGER,
                           amount INTEGER, year INTEGER);
        CREATE TABLE customers(id INTEGER PRIMARY KEY, region TEXT, segment TEXT);
        INSERT INTO customers VALUES(1,'east','small'),(2,'west','large');
        INSERT INTO sales VALUES(1,1,2,100,2024),(2,1,2,100,2024),
                                (3,2,1,90,2024),(4,1,2,30,2025);
        PRAGMA query_only=ON;
        BEGIN;
    """)
    yield conn
    conn.close()


@pytest.fixture
def dataset() -> Dataset:
    cat = Catalog(
        "v1",
        {r: Edge("sales", r, "customers", "id") for r in ("buyer", "seller")},
        {
            "region": Field("customers", "region", ("buyer",), "TEXT", "roles"),
            "seller_region": Field("customers", "region", ("seller",), "TEXT", "roles"),
            "segment": Field("customers", "segment", ("buyer",), "TEXT", "roles"),
            **{
                k: Field("sales", k, (), "INTEGER", "sales")
                for k in ("id", "year", "amount", "buyer")
            },
        },
        {"revenue": Sum("sales", "id", "amount", "USD", "pricing")},
    )
    return Dataset("demo", "store", "sales", "id", cat)


PLAN = Plan("v1", ("region",), (("year", 2024), ("segment", "small")), "revenue", "USD")
OUTPUT = (("region", "TEXT"), ("revenue", "INTEGER"))


def test_role_and_projection(db: sqlite3.Connection, dataset: Dataset) -> None:
    bound = compile_plan(db, dataset, PLAN, OUTPUT)
    assert bound.sql.count("LEFT JOIN") == 1 and "small" not in bound.sql
    assert _execute(db, bound) == (("east", 200),)
    detail = Plan("v1", ("region", "seller_region", "id", "year", "amount"))
    expected = (
        ("region", "TEXT"),
        ("seller_region", "TEXT"),
        ("id", "INTEGER"),
        ("year", "INTEGER"),
        ("amount", "INTEGER"),
    )
    q = compile_plan(db, dataset, detail, expected)
    assert q.sql.count("LEFT JOIN") == 2
    assert _execute(db, q)[0] == ("east", "west", 1, 2024, 100)
    with pytest.raises(Clarify):
        compile_plan(
            db,
            dataset,
            replace(detail, fields=detail.fields + ("buyer", "segment")),
            expected,
        )
    with pytest.raises(Clarify):
        compile_plan(db, dataset, detail, expected[::-1])


def test_preserve_replace_and_withdraw(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    change = Change("year", 2024, 2025)
    plan = revise(PLAN, (change,))
    assert _execute(db, compile_plan(db, dataset, plan, OUTPUT)) == (("east", 30),)
    assert revise(plan, (Change("year", 2025, None),)).filters == (
        ("segment", "small"),
    )
    for bad in [
        (change, change),
        (Change("year", 2023, 2025),),
        (Change("year", None, 2025),),
        (Change("year", 2024, True),),
        (Change("buyer", None, 1),),
    ]:
        with pytest.raises(Clarify):
            revise(PLAN, bad)


AUTHOR, CHECKER, READER = (
    Scope("demo", name, name, "test") for name in ("author", "reviewer", "consumer")
)
NEXT = revise(PLAN, (Change("year", 2024, 2025),))
CHOICE = Menu("report year 2025", (("2024", PLAN), ("2025", NEXT)))
CAP = Budget(model_calls=1, input_tokens=200, output_tokens=10)


def policy(scope: Scope) -> Access:
    if scope not in (AUTHOR, CHECKER, READER):
        raise PermissionError
    sources = {"vocab", "sales", "store", "pricing", "roles"}
    if scope != READER:
        sources.add(DRAFT)
    if scope != AUTHOR:
        sources.add(REVIEW)
    return Access(
        "v1",
        frozenset(sources),
        write=scope != READER,
        review=scope == CHECKER,
        propose=scope == AUTHOR,
    )


@pytest.fixture
def handoff() -> Handoff:
    agent = OntologyAgent(InMemoryJournal(), InMemoryGraph(), policy)
    schema = Ontology(
        "reports",
        version="1.0.0",
        nodes={
            k: NodeDef(properties={"name": P(str, unique=True)})
            for k in ("Report", "Definition")
        },
        relationships={
            RULE.relation: RelDef(
                source="Report", target="Definition", description="Approved plan."
            )
        },
    )
    vocab = agent.ontology.propose(
        AUTHOR, schema, (RULE,), source="vocab", span="manifest", valid_from=now()
    )
    agent.ontology.approve(CHECKER, vocab)
    return Handoff(agent, {})


@pytest.fixture
def key(handoff: Handoff, db: sqlite3.Connection, dataset: Dataset) -> str:
    draft = handoff.propose(AUTHOR, db, dataset, PLAN, OUTPUT, evidence="turn-one")
    handoff.agent.sync("demo")
    key = handoff.approve(CHECKER, db, dataset, draft, PLAN, OUTPUT, evidence="checked")
    handoff.agent.sync("demo")
    return key


def test_independent_review_and_lag(
    handoff: Handoff, db: sqlite3.Connection, dataset: Dataset
) -> None:
    draft = handoff.propose(AUTHOR, db, dataset, PLAN, OUTPUT, evidence="turn-one")
    handoff.agent.sync("demo")
    with pytest.raises(Clarify):
        handoff.read(READER, draft.key)
    with pytest.raises(PermissionError):
        handoff.approve(AUTHOR, db, dataset, draft, PLAN, OUTPUT, evidence="self")
    with pytest.raises(Clarify):
        handoff.approve(CHECKER, db, dataset, draft, NEXT, OUTPUT, evidence="changed")
    key = handoff.approve(CHECKER, db, dataset, draft, PLAN, OUTPUT, evidence="checked")
    with pytest.raises(Clarify):
        handoff.read(READER, key)


def test_consumer_rechecks_and_withdrawal(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    agent = OntologyAgent(handoff.agent.journal, handoff.agent.graph, policy)
    router = Router(policy, replace(handoff, agent=agent))
    result = router.run(READER, db, dataset, OUTPUT, previous=key)
    assert result.rows == (("east", 200),)
    assert result.usage == Usage(memory_reads=2)
    assert result.prior_receipt is not None
    assert "checked" in result.prior_receipt.usage.evidence_refs
    changes = (Change("year", 2024, 2025),)
    edited = router.run(READER, db, dataset, OUTPUT, previous=key, changes=changes)
    assert edited.rows == (("east", 30),) and edited.applied_changes == changes
    assert result.effective_plan == PLAN and edited.effective_plan == NEXT
    assert edited.route == "memory_sql_revised" and result.route == "memory_sql"
    assert handoff.records[key].proposal.plan == PLAN
    with pytest.raises(PermissionError):
        handoff.withdraw(READER, key)
    copy = replace(handoff, records=dict(handoff.records))
    handoff.withdraw(CHECKER, key)
    assert key not in handoff.records
    with pytest.raises(Clarify):
        copy.read(READER, key)


def test_block_changed_catalog_or_policies(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    cat = dataset.catalog
    router = Router(policy, handoff)
    for bad in (
        replace(
            cat, edges={**cat.edges, "buyer": replace(cat.edges["buyer"], key="seller")}
        ),
        replace(cat, fields={**cat.fields, "region": cat.fields["seller_region"]}),
        replace(cat, version="v2"),
        replace(cat, edges={}),
    ):
        with pytest.raises(Clarify):
            router.run(READER, db, replace(dataset, catalog=bad), OUTPUT, previous=key)
    with pytest.raises(PermissionError):
        router.run(
            READER, db, replace(dataset, workspace_id="other"), OUTPUT, previous=key
        )
    original = policy(READER)
    for grant in (
        replace(original, version="v2"),
        replace(original, sources=original.sources - {"pricing"}),
        replace(original, sources=original.sources - {REVIEW}),
    ):

        def restricted(scope: Scope, g: Access = grant) -> Access:
            return g

        handoff.agent.access = restricted
        with pytest.raises((PermissionError, Clarify)):
            router.run(READER, db, dataset, OUTPUT, previous=key)
    handoff.agent.access = policy
    item = handoff.records[key]
    handoff.records[key] = replace(item, proposal=replace(item.proposal, plan=NEXT))
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, previous=key)


def test_conflict_and_revocation_during_execution(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    handoff.agent.remember(
        CHECKER,
        RULE.relation,
        "source",
        key,
        "other",
        source=REVIEW,
        span="other",
        request_id="conflict",
    )
    handoff.agent.sync("demo")
    with pytest.raises(Clarify):
        handoff.read(READER, key)


def test_changed_during_sql(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    def withdraw(query: str) -> None:
        if query.startswith("SELECT a1."):
            handoff.withdraw(CHECKER, key)

    db.set_trace_callback(withdraw)
    with pytest.raises(Clarify):
        Router(policy, handoff).run(READER, db, dataset, OUTPUT, previous=key)
    assert key not in handoff.records


def test_no_silent_fallback(
    db: sqlite3.Connection, dataset: Dataset, handoff: Handoff, key: str
) -> None:
    router = Router(
        policy, handoff, Selector(len, lambda *_: pytest.fail("unexpected selector"))
    )
    result = router.run(
        READER, db, dataset, OUTPUT, plan=PLAN, budget=Budget(memory_reads=0)
    )
    assert result.route == "sql" and result.usage == Usage()
    for kwargs in (
        {},
        {"menu": CHOICE},
        {"previous": key, "plan": PLAN},
        {"previous": "missing"},
        {"previous": key, "budget": Budget(memory_reads=1)},
        {"menu": CHOICE, "budget": replace(CAP, input_tokens=1)},
    ):
        with pytest.raises(Clarify):
            router.run(READER, db, dataset, OUTPUT, **kwargs)


@pytest.mark.parametrize(
    "reply", ["SELECT 1", "-1", "1 0", "2", "1.0", '{"plan":1}', ""]
)
def test_selector_rejects_instead_of_running_sql(
    db: sqlite3.Connection, dataset: Dataset, reply: str
) -> None:
    router = Router(policy, selector=Selector(len, lambda *_: Completion(reply, 15, 4)))
    meter = Usage()
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=meter)
    assert meter == Usage(model_calls=1, input_tokens=15, output_tokens=4)


def test_selector_budget(db: sqlite3.Connection, dataset: Dataset) -> None:
    def select(prompt: str, cap: int) -> Completion:
        assert "SELECT" not in prompt and cap == 10
        return Completion("1", 160, 1)

    router = Router(policy, selector=Selector(len, select))
    result = router.run(READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP)
    assert result.rows == (("east", 30),) and result.usage.model_calls == 1
    assert result.choice_index == 1 and result.prior_receipt is None
    assert result.effective_plan == NEXT
    with pytest.raises(Clarify):
        router.run(
            READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=result.usage
        )

    def timeout(*args: object) -> Completion:
        raise TimeoutError

    meter = Usage()
    with pytest.raises(Clarify):
        replace(router, selector=Selector(len, timeout)).run(
            READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=meter
        )
    assert meter.model_calls == 1 and meter.input_tokens is None
    with pytest.raises(Clarify):
        replace(router, selector=Selector(len, lambda *_: Completion("1", 4, 11))).run(
            READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP
        )


def test_shape_schema_and_types(db: sqlite3.Connection, dataset: Dataset) -> None:
    for bad in (
        replace(PLAN, unit="EUR"),
        replace(PLAN, filters=(("year", True),)),
        replace(PLAN, filters=(("year", 2**63),)),
        replace(PLAN, fields=("region;drop",)),
        replace(PLAN, filters=(("year", 2024), ("year", 2025))),
    ):
        with pytest.raises(Clarify):
            compile_plan(db, dataset, bad, OUTPUT)
    value = "' OR 1=1 --"
    attack = replace(PLAN, filters=(("segment", value),))
    assert value not in compile_plan(db, dataset, attack, OUTPUT).sql
    assert Router(policy).run(READER, db, dataset, OUTPUT, plan=attack).rows == ()
    with pytest.raises(Clarify):
        Router(policy).run(
            READER,
            db,
            dataset,
            OUTPUT,
            plan=replace(PLAN, filters=()),
            budget=Budget(rows=1),
        )
    db.rollback()
    with pytest.raises(Clarify):
        compile_plan(db, dataset, PLAN, OUTPUT)
    db.executescript("""
        PRAGMA query_only=OFF;
        ALTER TABLE customers RENAME TO old;
        CREATE TABLE customers(id INTEGER, region TEXT, segment TEXT);
        INSERT INTO customers SELECT * FROM old;
        INSERT INTO customers SELECT * FROM old;
        PRAGMA query_only=ON;
        BEGIN;
    """)
    with pytest.raises(Clarify, match="primary key"):
        compile_plan(db, dataset, PLAN, OUTPUT)


def test_restore_private_record_requires_current_review(
    handoff: Handoff, key: str
) -> None:
    payload = handoff.records[key].to_json()
    saved = Reviewed.from_json(payload)
    assert saved == handoff.records[key]
    for malformed in ("{}", payload.replace("report-v1", "report-v2"), payload[:-1]):
        with pytest.raises(Clarify):
            Reviewed.from_json(malformed)
    for corrupt in (
        replace(saved, reviewer=AUTHOR),
        Reviewed.from_json(payload.replace("2024", "2025")),
        replace(saved, revision=saved.revision + 1),
    ):
        with pytest.raises(Clarify):
            replace(handoff, records={key: corrupt}).read(READER, key)
    clone = replace(handoff, records={key: saved})
    assert clone.read(READER, key)[0] == saved
    handoff.withdraw(CHECKER, key)
    with pytest.raises(Clarify):
        clone.read(READER, key)


def test_pg_filter_contract() -> None:
    from seocho.semantic_layer.verified_sql import _validate

    field = Field("lookup", "uuid", (), "UUID", "directory")
    uuid = "10000000-0000-0000-0000-00000000000f"
    _validate(field, uuid)
    for bad in (uuid.upper(), "wrong", uuid.replace("-", "")):
        with pytest.raises(Clarify):
            _validate(field, bad)


def test_menu_separates_current_request_from_history(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    import json

    def select(prompt: str, cap: int) -> Completion:
        body = json.loads(prompt.splitlines()[-1])
        assert body["question"] == "report year 2025"
        assert body["previous_question"] == "report year 2024"
        assert set(body) == {"question", "previous_question", "options"}
        assert cap == 10
        return Completion("1", 99, 1)

    request = replace(CHOICE, previous_question="report year 2024")
    router = Router(policy, selector=Selector(lambda _: 99, select))
    result = router.run(READER, db, dataset, OUTPUT, menu=request, budget=CAP)
    assert result.rows == (("east", 30),) and result.choice_index == 1
