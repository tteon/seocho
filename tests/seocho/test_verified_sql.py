"""Independent host output contracts and scoped, reviewed follow-ups."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from typing import Any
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
from seocho.semantic_layer.report_paths import Column, Lookup, resolve
from seocho.semantic_layer.tool_routing import next_action, named_choice
from seocho.semantic_layer.role_sql import Catalog, Clarify, Edge, Field, Sum
from seocho.semantic_layer.sql_handoff import DRAFT, REVIEW, RULE, Handoff, Reviewed
from seocho.semantic_layer.sql_router import (
    Advice,
    Budget,
    Completion,
    Confirmed,
    Menu,
    Router,
    Selector,
    ToolSelector,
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
    edits = ((Change("year", 2024, 2025),), (Change("segment", "small", None),))
    draft = handoff.propose(
        AUTHOR, db, dataset, PLAN, OUTPUT, evidence="turn-one", allowed_edits=edits
    )
    handoff.agent.sync("demo")
    key = handoff.approve(
        CHECKER,
        db,
        dataset,
        draft,
        PLAN,
        OUTPUT,
        evidence="checked",
        allowed_edits=edits,
    )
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


LOOKUP = Lookup(
    "v1",
    (Column("customers", "region"),),
    (
        (Column("sales", "year"), 2024),
        (Column("customers", "segment", ("buyer",)), "small"),
    ),
    "revenue",
    "USD",
)


def test_paths_need_roles_for_each_reference(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    router = Router(policy)
    with pytest.raises(Clarify, match="ambiguous"):
        router.run(READER, db, dataset, OUTPUT, lookup=LOOKUP)
    explicit = replace(LOOKUP, fields=(Column("customers", "region", ("buyer",)),))
    result = router.run(READER, db, dataset, OUTPUT, lookup=explicit)
    assert result.effective_plan == PLAN and result.route == "role_sql"
    assert result.usage == Usage()
    assert result.rows == router.run(READER, db, dataset, OUTPUT, plan=PLAN).rows
    with pytest.raises(Clarify, match="ambiguous"):
        resolve(
            dataset,
            replace(explicit, filters=((Column("customers", "segment"), "small"),)),
        )
    with pytest.raises(Clarify, match="one route"):
        router.run(READER, db, dataset, OUTPUT, lookup=explicit, plan=PLAN)
    with pytest.raises(Clarify, match="stale"):
        resolve(dataset, replace(explicit, version="v2"))
    with pytest.raises(Clarify, match="missing"):
        resolve(dataset, replace(explicit, fields=(Column("unknown", "name"),)))
    with pytest.raises(Clarify, match="approved"):
        resolve(
            dataset,
            replace(explicit, fields=(Column("customers", "region", ("fake",)),)),
        )


def test_discovery_includes_longer_paths_and_skips_cycles(dataset: Dataset) -> None:
    def graph(extra: dict[str, Edge]) -> Dataset:
        edges = {"buyer": dataset.catalog.edges["buyer"], **extra}
        return replace(dataset, catalog=replace(dataset.catalog, edges=edges))

    assert resolve(graph({"loop": Edge("sales", "id", "sales", "id")}), LOOKUP) == PLAN
    with pytest.raises(Clarify, match="ambiguous"):
        resolve(
            graph(
                {
                    "via": Edge("sales", "seller", "users", "id"),
                    "other": Edge("users", "id", "customers", "id"),
                }
            ),
            LOOKUP,
        )
    with pytest.raises(Clarify, match="incomplete"):
        resolve(
            graph(
                {
                    f"r{i}": Edge(f"t{i - 1}" if i else "sales", "id", f"t{i}", "id")
                    for i in range(9)
                }
            ),
            LOOKUP,
        )
    with pytest.raises(Clarify, match="budget"):
        resolve(
            graph({f"r{i}": Edge("sales", "id", f"t{i}", "id") for i in range(4096)}),
            LOOKUP,
        )


def test_required_filter_must_survive_all_routes(
    db: sqlite3.Connection, dataset: Dataset, handoff: Handoff, key: str
) -> None:
    router = Router(
        policy,
        handoff,
        ToolSelector(lambda _: 1, lambda _: pytest.fail("unexpected model call")),
    )
    for kwargs in (
        dict(plan=replace(PLAN, filters=PLAN.filters[:1])),
        dict(previous=key, changes=(Change("segment", "small", None),)),
        dict(
            lookup=replace(
                LOOKUP,
                fields=(Column("customers", "region", ("buyer",)),),
                filters=LOOKUP.filters[:1],
            )
        ),
        dict(
            menu=replace(
                CHOICE,
                options=(
                    ("first", PLAN),
                    ("second", replace(NEXT, filters=NEXT.filters[:1])),
                ),
            )
        ),
    ):
        with pytest.raises(Clarify, match="missing required"):
            router.run(
                READER,
                db,
                dataset,
                OUTPUT,
                budget=CAP,
                required_filters=("segment",),
                **kwargs,
            )


def tool_response(args: str = '{"choice":1}') -> dict[str, Any]:
    call = {
        "id": "t",
        "type": "function",
        "function": {"name": "choose_report", "arguments": args},
    }
    return {
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {"role": "assistant", "tool_calls": [call]},
            }
        ],
        "usage": {"prompt_tokens": 140, "completion_tokens": 7},
    }


def test_only_labels_go_to_tool(db: sqlite3.Connection, dataset: Dataset) -> None:
    def answer(request: dict[str, Any]) -> dict[str, Any]:
        assert request["tool_choice"] == named_choice("choose_report")
        assert request["max_tokens"] == 10
        params = request["tools"][0]["function"]["parameters"]
        assert params["properties"]["choice"]["enum"] == [-1, 0, 1]
        assert params["additionalProperties"] is False
        assert json.loads(request["messages"][1]["content"]) == dict(
            question=CHOICE.question,
            options=["2024", "2025"],
            previous_question="year 2024",
        )
        return tool_response()

    r = Router(policy, selector=ToolSelector(lambda _: 150, answer))
    report = r.run(
        READER,
        db,
        dataset,
        OUTPUT,
        menu=replace(CHOICE, previous_question="year 2024"),
        budget=CAP,
    )
    assert report.usage == Usage(model_calls=1, input_tokens=140, output_tokens=7)
    assert report.effective_plan == NEXT and report.rows == (("east", 30),)
    with pytest.raises(Clarify, match="input budget"):
        r.run(
            READER,
            db,
            dataset,
            OUTPUT,
            menu=CHOICE,
            budget=replace(CAP, input_tokens=149),
        )


@pytest.mark.parametrize(
    "args",
    [
        '{"choice":true}',
        '{"choice":1.0}',
        '{"choice":-1}',
        '{"choice":2}',
        '{"choice":"1"}',
        '{"choice":0,"choice":1}',
        '{"choice":1,"sql":"x"}',
        "[]",
        "bad",
    ],
)
def test_tool_arguments_are_strict(
    args: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    meter = Usage()
    router = Router(
        policy, selector=ToolSelector(lambda _: 150, lambda _: tool_response(args))
    )
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=meter)
    assert meter == Usage(model_calls=1, input_tokens=140, output_tokens=7)


@pytest.mark.parametrize("bad", [None, False, True, "10", 1.5, 0, -1])
def test_bad_usage_is_never_reported_as_valid(
    db: sqlite3.Connection, dataset: Dataset, bad: object
) -> None:
    reply = tool_response()
    reply["usage"]["prompt_tokens"] = bad
    meter = Usage()
    selector = ToolSelector(lambda _: 150, lambda _: reply)
    with pytest.raises(Clarify, match="provider accounting"):
        Router(policy, selector=selector).run(
            READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=meter
        )
    assert meter == Usage(model_calls=1, input_tokens=None, output_tokens=None)


@pytest.mark.parametrize(
    "case",
    (
        "name",
        "multiple",
        "truncated",
        "empty",
        "missing_usage",
        "overrun",
        "revoked",
    ),
)
def test_no_fallback_for_bad_responses_or_lost_access(
    db: sqlite3.Connection, dataset: Dataset, case: str
) -> None:
    reply = tool_response()
    item = reply["choices"][0]
    calls = item["message"]["tool_calls"]
    if case == "name":
        calls[0]["function"]["name"] = "submit"
    if case == "multiple":
        calls.extend(calls)
    if case == "truncated":
        item["finish_reason"] = "length"
    if case == "empty":
        reply["choices"] = []
    if case == "missing_usage":
        del reply["usage"]
    if case == "overrun":
        reply["usage"]["completion_tokens"] = 11
    meter = Usage()

    def access(scope: Scope) -> Access:
        if meter.model_calls and case == "revoked":
            raise PermissionError
        return policy(scope)

    router = Router(access, selector=ToolSelector(lambda _: 150, lambda _: reply))
    with pytest.raises(PermissionError if case == "revoked" else Clarify):
        router.run(READER, db, dataset, OUTPUT, menu=CHOICE, budget=CAP, usage=meter)
    assert meter.model_calls == 1


@pytest.mark.parametrize(
    "turns,tools,ask,submit,need,draft,want",
    [
        (0, 1, True, True, False, True, "stop"),
        (4, 0, True, True, True, False, "stop"),
        (4, 2, True, True, True, True, "ask_user"),
        (1, 4, True, True, True, True, "stop"),
        (2, 4, False, True, True, True, "stop"),
        (1, 3, False, True, False, False, "submit"),
        (5, 3, True, True, False, True, "submit"),
        (2, 4, False, True, False, False, "auto"),
        (5, 1, True, False, False, True, "stop"),
        (3, 4, True, False, False, True, "auto"),
    ],
)
def test_schedule(
    turns: int, tools: int, ask: bool, submit: bool, need: bool, draft: bool, want: str
) -> None:
    assert (
        next_action(
            turns_left=turns,
            tools_left=tools,
            can_ask=ask,
            can_submit=submit,
            needs_clarification=need,
            has_draft=draft,
        )
        == want
    )


def test_edits_require_separate_review(
    handoff: Handoff, db: sqlite3.Connection, dataset: Dataset
) -> None:
    alternatives = ((Change("year", 2024, 1),),)
    draft = handoff.propose(
        AUTHOR, db, dataset, PLAN, OUTPUT, evidence="a", allowed_edits=alternatives
    )
    handoff.agent.sync("demo")
    for mismatch in ((), ((Change("year", 2024, True),),)):
        with pytest.raises(Clarify, match="disagrees"):
            handoff.approve(
                CHECKER,
                db,
                dataset,
                draft,
                PLAN,
                OUTPUT,
                evidence="r",
                allowed_edits=mismatch,
            )
    with pytest.raises(Clarify, match="filter type"):
        handoff.propose(
            AUTHOR,
            db,
            dataset,
            PLAN,
            OUTPUT,
            evidence="a",
            allowed_edits=((Change("year", 2024, True),),),
        )
    with pytest.raises(Clarify, match="out of range"):
        handoff.propose(
            AUTHOR,
            db,
            dataset,
            PLAN,
            OUTPUT,
            evidence="a",
            allowed_edits=((Change("year", 2024, 2**63),),),
        )


def test_cannot_mix_alternatives_or_forge_approval(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    record = handoff.records[key]
    handoff.records[key] = Reviewed.from_json(record.to_json())
    router = Router(policy, handoff)
    a, b = record.proposal.allowed_edits
    extra = (Change("year", 2024, 2030),)
    for edits in (a + b, extra, (Change("year", 2024, None),)):
        with pytest.raises(Clarify, match="not reviewed"):
            router.run(READER, db, dataset, OUTPUT, previous=key, changes=edits)
    handoff.records[key] = replace(
        record, proposal=replace(record.proposal, allowed_edits=(extra,))
    )
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, previous=key, changes=extra)


def test_value_edit_binds_once_on_current_snapshot(
    handoff: Handoff, key: str, db: sqlite3.Connection, dataset: Dataset
) -> None:
    queries: list[str] = []
    db.set_trace_callback(queries.append)
    try:
        result = Router(policy, handoff).run(
            READER,
            db,
            dataset,
            OUTPUT,
            previous=key,
            changes=(Change("year", 2024, 2025),),
        )
    finally:
        db.set_trace_callback(None)
    assert result.rows == (("east", 30),)
    assert sum(q.startswith("PRAGMA main.table_info") for q in queries) == 2


def test_fact_and_explicit_paths_skip_relationship_discovery(dataset: Dataset) -> None:
    class NoScan(dict[str, Edge]):
        def __iter__(self) -> Iterator[str]:
            raise AssertionError("no iteration")

        def __len__(self) -> int:
            raise AssertionError("no index needed")

    catalog = replace(dataset.catalog, edges=NoScan(dataset.catalog.edges))
    lookup = replace(
        LOOKUP,
        fields=(Column("customers", "region", ("buyer",)),),
        filters=((Column("sales", "year"), 2024),),
    )
    assert resolve(replace(dataset, catalog=catalog), lookup).fields == ("region",)


def test_primary_key_index_can_override_sqlite_join_collation() -> None:
    from contextlib import closing

    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE orders(id INTEGER PRIMARY KEY,buyer TEXT,amount INTEGER);
        INSERT INTO orders VALUES(1,'a',100);
        CREATE TABLE dim(id TEXT COLLATE NOCASE,region TEXT,PRIMARY KEY(id COLLATE BINARY));
        INSERT INTO dim VALUES('a','east'),('A','east');
        PRAGMA query_only=ON;
        BEGIN;
        """)
        cat = Catalog(
            "v1",
            {"buyer": Edge("orders", "buyer", "dim", "id")},
            {"region": Field("dim", "region", ("buyer",), "TEXT", "roles")},
            {"revenue": Sum("orders", "id", "amount", "USD", "pricing")},
        )
        with pytest.raises(Clarify, match="collation"):
            compile_plan(
                db,
                Dataset("demo", "store", "orders", "id", cat),
                replace(PLAN, filters=()),
                OUTPUT,
            )


CONFIRM_CAP = Budget(memory_reads=3)


def test_preview_and_confirm_reviewed_edit(
    db: sqlite3.Connection, dataset: Dataset, handoff: Handoff, key: str
) -> None:
    router = Router(
        policy, handoff, Selector(len, lambda *_: pytest.fail("unexpected model"))
    )
    trace: list[str] = []
    db.set_trace_callback(trace.append)
    meter = Usage()
    preview = router.preview(
        READER,
        db,
        dataset,
        OUTPUT,
        previous=key,
        changes=(Change("year", 2024, 2025),),
        required_filters=("year",),
        usage=meter,
    )
    assert preview.plan == NEXT
    assert preview.field_roles == (("buyer",),)
    assert preview.filter_roles == ((), ("buyer",))
    assert preview.revision == handoff.records[key].revision
    assert key not in repr(preview)
    assert meter == Usage(memory_reads=1)
    assert not any(s.startswith(("SELECT 1 FROM main.", "SELECT a1.")) for s in trace)
    report = router.run(
        READER,
        db,
        dataset,
        OUTPUT,
        confirmed=Confirmed(preview, NEXT),
        required_filters=("year",),
        budget=CONFIRM_CAP,
    )
    assert report.route == "confirmed_sql" and report.rows == (("east", 30),)
    assert report.usage == Usage(memory_reads=3)
    assert report.applied_changes == preview.changes
    assert report.prior_receipt is not None


def test_confirmation_must_match_current_intent_and_review(
    db: sqlite3.Connection, dataset: Dataset, handoff: Handoff, key: str
) -> None:
    router = Router(policy, handoff)
    preview = router.preview(READER, db, dataset, OUTPUT, previous=key)
    trace: list[str] = []
    db.set_trace_callback(trace.append)
    for stale in (
        replace(preview, field_roles=(("seller",),)),
        replace(preview, filter_roles=((), ("seller",))),
        replace(preview, review_id="older-review"),
        replace(preview, revision=preview.revision + 1),
        replace(preview, required_filters=("year",)),
        replace(preview, plan=NEXT),
    ):
        with pytest.raises(Clarify):
            router.run(
                READER,
                db,
                dataset,
                OUTPUT,
                confirmed=Confirmed(stale, PLAN),
                budget=CONFIRM_CAP,
            )
    for intent in (
        NEXT,
        replace(PLAN, fields=("seller_region",)),
        replace(PLAN, unit="EUR"),
    ):
        with pytest.raises(Clarify):
            router.run(
                READER,
                db,
                dataset,
                OUTPUT,
                confirmed=Confirmed(preview, intent),
                budget=CONFIRM_CAP,
            )
    selected = Confirmed(preview, PLAN)
    for extra in (
        {"previous": key},
        {"plan": PLAN},
        {"changes": (Change("year", 2024, 2025),)},
    ):
        with pytest.raises(Clarify):
            router.run(
                READER,
                db,
                dataset,
                OUTPUT,
                confirmed=selected,
                budget=CONFIRM_CAP,
                **extra,
            )
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, confirmed=selected)
    with pytest.raises(PermissionError):
        router.run(CHECKER, db, dataset, OUTPUT, confirmed=selected, budget=CONFIRM_CAP)
    with pytest.raises(Clarify):
        router.preview(
            READER,
            db,
            dataset,
            OUTPUT,
            previous=key,
            changes=(Change("segment", "small", None),),
            required_filters=("segment",),
        )
    wrong = replace(dataset.catalog.fields["region"], role=("seller",))
    cat = replace(dataset.catalog, fields={**dataset.catalog.fields, "region": wrong})
    with pytest.raises(Clarify):
        router.run(
            READER,
            db,
            replace(dataset, catalog=cat),
            OUTPUT,
            confirmed=selected,
            budget=CONFIRM_CAP,
        )
    handoff.withdraw(CHECKER, key)
    with pytest.raises(Clarify):
        router.run(READER, db, dataset, OUTPUT, confirmed=selected, budget=CONFIRM_CAP)
    assert not any(s.startswith(("SELECT 1 FROM main.", "SELECT a1.")) for s in trace)


@pytest.mark.parametrize("stage", ["guard", "report"])
@pytest.mark.parametrize("action", ["revoke", "policy"])
def test_review_change_from_another_worker(
    db: sqlite3.Connection,
    dataset: Dataset,
    handoff: Handoff,
    key: str,
    stage: str,
    action: str,
) -> None:
    grant = policy(READER)
    router = Router(lambda _: grant, handoff)
    selected = Confirmed(
        router.preview(READER, db, dataset, OUTPUT, previous=key), PLAN
    )
    trace: list[str] = []
    marker = "SELECT 1 FROM main." if stage == "guard" else "SELECT a1."

    def change() -> None:
        nonlocal grant
        if action == "revoke":
            handoff.withdraw(CHECKER, key)
        else:
            grant = replace(grant, version="v2")

    with ThreadPoolExecutor(max_workers=1) as pool:

        def checkpoint(sql: str) -> None:
            trace.append(sql)
            if sql.startswith(marker):
                pool.submit(change).result(timeout=5)

        db.set_trace_callback(checkpoint)
        meter = Usage()
        with pytest.raises(Clarify if action == "revoke" else PermissionError):
            router.run(
                READER,
                db,
                dataset,
                OUTPUT,
                confirmed=selected,
                budget=CONFIRM_CAP,
                usage=meter,
            )
    assert any(s.startswith(marker) for s in trace)
    assert any(s.startswith("SELECT a1.") for s in trace) == (stage == "report")
    assert meter == Usage(memory_reads=2 if stage == "guard" else 3)
    if action == "revoke":
        assert key not in handoff.records
    else:
        assert grant.version == "v2"


def test_suggest_can_compare_roles_without_reporting(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    trace: list[str] = []
    db.set_trace_callback(trace.append)
    seller = replace(PLAN, fields=("seller_region",))
    menu = Menu(
        "Which region?", (("Buyer's region", PLAN), ("Seller's region", seller))
    )
    outputs = (OUTPUT, (("seller_region", "TEXT"), ("revenue", "INTEGER")))

    def complete(request: dict[str, Any]) -> dict[str, Any]:
        assert json.loads(request["messages"][1]["content"]) == {
            "question": "Which region?",
            "options": ["Buyer's region", "Seller's region"],
        }
        return tool_response()

    router = Router(policy, selector=ToolSelector(lambda _: 150, complete))
    advice = router.suggest(
        READER, db, dataset, menu, outputs, required_filters=("year",), budget=CAP
    )
    assert advice == Advice(
        1, "Seller's region", Usage(model_calls=1, input_tokens=140, output_tokens=7)
    )
    assert not any(s.startswith(("SELECT 1 FROM main.", "SELECT a1.")) for s in trace)
    assert "Seller" not in repr(advice)


def test_suggestions_require_authorized_options_and_an_explicit_budget(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    router = Router(
        policy, selector=ToolSelector(lambda _: 100, lambda _: pytest.fail("sent"))
    )
    for menu, outputs, budget in (
        (CHOICE, (OUTPUT,), CAP),
        (CHOICE, (OUTPUT, OUTPUT), Budget()),
        (replace(CHOICE, options=CHOICE.options[:1]), (OUTPUT,), CAP),
        (CHOICE, (OUTPUT, OUTPUT[::-1]), CAP),
        (CHOICE, (OUTPUT, OUTPUT), replace(CAP, input_tokens=99)),
    ):
        with pytest.raises(Clarify):
            router.suggest(READER, db, dataset, menu, outputs, budget=budget)
    with pytest.raises(Clarify):
        router.suggest(
            READER,
            db,
            dataset,
            CHOICE,
            (OUTPUT, OUTPUT),
            required_filters=("missing",),
            budget=CAP,
        )
    with pytest.raises(Clarify):
        router.suggest(
            READER,
            db,
            dataset,
            CHOICE,
            (OUTPUT, OUTPUT),
            usage=Usage(model_calls=1),
            budget=CAP,
        )
    with pytest.raises(PermissionError):
        router.suggest(
            READER,
            db,
            replace(dataset, workspace_id="other"),
            CHOICE,
            (OUTPUT, OUTPUT),
            budget=CAP,
        )
    grant = policy(READER)
    restricted = replace(
        router, policy=lambda _: replace(grant, sources=grant.sources - {"roles"})
    )
    with pytest.raises(PermissionError):
        restricted.suggest(READER, db, dataset, CHOICE, (OUTPUT, OUTPUT), budget=CAP)


def test_abstention_and_revoked_advice_return_no_choice(
    db: sqlite3.Connection, dataset: Dataset
) -> None:
    grant = policy(READER)

    def revoke(request: dict[str, Any]) -> dict[str, Any]:
        nonlocal grant
        grant = replace(grant, version="v2")
        return tool_response()

    router = Router(lambda _: grant, selector=ToolSelector(lambda _: 150, revoke))
    with pytest.raises(PermissionError):
        router.suggest(READER, db, dataset, CHOICE, (OUTPUT, OUTPUT), budget=CAP)
    abstain = replace(
        router,
        selector=ToolSelector(lambda _: 150, lambda _: tool_response('{"choice":-1}')),
    )
    meter = Usage()
    with pytest.raises(Clarify):
        abstain.suggest(
            READER, db, dataset, CHOICE, (OUTPUT, OUTPUT), budget=CAP, usage=meter
        )
    assert meter == Usage(model_calls=1, input_tokens=140, output_tokens=7)
