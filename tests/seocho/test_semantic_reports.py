"""Closed aggregate menu over real, independently reviewed agent memory."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import replace
from typing import Any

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
from seocho.connectors.auto_ontology import AutoOntologyCatalog
from seocho.semantic_layer.relationships import Registry, Relationship, candidate
from seocho.semantic_layer.report_paths import Column, Lookup, resolve
from seocho.semantic_layer.role_sql import (
    Catalog,
    Clarify,
    CompositeEdge,
    Edge,
    Field,
    Sum,
    ident,
)
from seocho.semantic_layer.semantic_reports import ApprovedReport, SemanticReports
from seocho.semantic_layer.sql_handoff import DRAFT, REVIEW, RULE, Handoff
from seocho.semantic_layer.sql_router import Router
from seocho.semantic_layer.verified_sql import Dataset, compile_plan

AUTHOR, CHECKER, READER, SECOND = (
    Scope("demo", name, name, "test")
    for name in ("author", "reviewer", "consumer", "other")
)
FACT = "WaybillLedger"
TARGET = "HubDirectory"
METRIC = "completed_deliveries"
ROLES = ("pickup", "destination")
DENIED = {"error": "report_unavailable"}


def policy(scope: Scope) -> Access:
    if scope not in (AUTHOR, CHECKER, READER, SECOND):
        raise PermissionError
    sources = {"vocab", "fleet", "labels", "dispatch", "routes", REVIEW}
    if scope in (AUTHOR, CHECKER):
        sources.add(DRAFT)
    return Access(
        "v1",
        frozenset(sources),
        write=scope in (AUTHOR, CHECKER),
        review=scope == CHECKER,
        propose=scope == AUTHOR,
    )


def memory() -> Handoff:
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


def fields() -> dict[str, Field]:
    return {
        **{
            role + "_region": Field(TARGET, "Zone", (role,), "TEXT", "labels")
            for role in ROLES
        },
        "period": Field(FACT, "Batch", (), "TEXT", "dispatch"),
    }


def approve(
    handoff: Handoff, db: Any, data: Dataset, role: str, period: str
) -> ApprovedReport:
    cat = data.catalog
    name = role + "_region"
    filters = ((Column(FACT, "Batch", ()), period),)
    if "tenant" in cat.fields:
        filters += ((Column(FACT, "Tenant", ()), "A"),)
    plan = resolve(
        data,
        Lookup(
            cat.version,
            (Column(TARGET, "Zone", (role,)),),
            filters,
            METRIC,
            "parcels",
        ),
    )
    output = ((name, "TEXT"), (METRIC, "INTEGER"))
    draft = handoff.propose(AUTHOR, db, data, plan, output, evidence="dispatch")
    handoff.agent.sync("demo")
    key = handoff.approve(CHECKER, db, data, draft, plan, output, evidence="verified")
    handoff.agent.sync("demo")
    return ApprovedReport(key, plan, output, frozenset({"East", "West"}))


@pytest.fixture
def tool() -> Iterator[SemanticReports]:
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE WaybillLedger(No INTEGER PRIMARY KEY, Pickup INTEGER, Destination INTEGER, Qty INTEGER, Batch TEXT);
        CREATE TABLE HubDirectory(Id INTEGER PRIMARY KEY, Zone TEXT);
        INSERT INTO HubDirectory VALUES (1,'East'), (2,'West');
        INSERT INTO WaybillLedger VALUES (1,1,2,2,'june'), (2,1,2,2,'june'), (3,2,1,1,'june'), (4,1,2,9,'july');
        PRAGMA query_only=ON;
        BEGIN;
    """)
    cat = Catalog(
        "v1",
        {r: Edge(FACT, r.title(), TARGET, "Id") for r in ROLES},
        fields(),
        {METRIC: Sum(FACT, "No", "Qty", "parcels", "dispatch")},
        {r: "routes" for r in ROLES},
    )
    data = Dataset("demo", "fleet", FACT, "No", cat)
    handoff = memory()
    choices = tuple(approve(handoff, db, data, r, "june") for r in ROLES)

    @contextmanager
    def snapshot(scope: Scope) -> Iterator[tuple[Any, Dataset]]:
        yield db, data

    try:
        yield SemanticReports(Router(policy, handoff), READER, snapshot, choices)
    finally:
        db.close()


def test_role_specific_public_result_and_reuse(tool: SemanticReports) -> None:
    with tool.snapshot(READER) as (db, data):
        with pytest.raises(Clarify, match="ambiguous"):
            resolve(data, Lookup("v1", (Column(TARGET, "Zone"),)))
        choice = tool.reports[0]
        assert "routes" in compile_plan(db, data, choice.plan, choice.output).sources
    schema = tool.schema()
    assert schema and schema["function"]["parameters"]["additionalProperties"] is False
    for scope in (READER, SECOND):
        for role, expected in zip(
            ROLES, ([["East", 4], ["West", 1]], [["East", 1], ["West", 4]]), strict=True
        ):
            args = dict(metric=METRIC, dimension=role + "_region", period="june")
            result = replace(tool, scope=scope).invoke(
                json.dumps(args), confirmed=tool.reports[ROLES.index(role)]
            )
            assert result == {**args, "rows": expected}
            for private in (
                FACT,
                TARGET,
                "Batch",
                "Zone",
                "routes",
                choice.key,
                "SELECT",
            ):
                assert private not in json.dumps([schema, result])


@pytest.mark.parametrize(
    "raw",
    [
        "null",
        "{}",
        '{"metric":"completed_deliveries","period":"june"}',
        '{"metric":"completed_deliveries","dimension":"pickup_region","period":"june","period":"june"}',
        *[
            json.dumps(
                dict(
                    dict(metric=METRIC, dimension="pickup_region", period="june"),
                    **edit,
                )
            )
            for edit in (
                dict(sql="SELECT 1"),
                dict(scope="demo"),
                dict(period="july"),
                dict(metric=True),
                dict(dimension="region"),
                dict(dimension="pickup_region;"),
                dict(period="x" * 1024),
            )
        ],
    ],
)
def test_bad_arguments_never_open_snapshot(tool: SemanticReports, raw: str) -> None:
    def forbidden(scope: Scope) -> Any:
        pytest.fail("unexpected access")

    assert (
        replace(tool, snapshot=forbidden).invoke(raw, confirmed=tool.reports[0])
        == DENIED
    )


def test_review_rechecked_after_advertisement(tool: SemanticReports) -> None:
    a, b = tool.reports
    args = dict(metric=METRIC, dimension="pickup_region", period="june")
    assert tool.schema()
    for bad in (
        replace(tool, scope=replace(READER, workspace_id="other")),
        replace(tool, reports=(replace(a, key=b.key),)),
        replace(tool, reports=(a, a)),
        replace(tool, required_filters=("tenant",)),
    ):
        assert bad.schema() is None
        assert bad.query(**args) == DENIED
    hidden = replace(tool, reports=(replace(a, values=frozenset({"East"})),))
    assert hidden.query(**args) == DENIED
    assert tool.router.memory
    tool.router.memory.withdraw(CHECKER, a.key)
    assert tool.schema() is None
    assert tool.query(**args) == DENIED


def test_changed_source_and_grant(tool: SemanticReports) -> None:
    def restricted(s: Scope) -> Access:
        return replace(policy(s), sources=policy(s).sources - {"routes"})

    assert (
        replace(tool, router=replace(tool.router, policy=restricted)).schema() is None
    )

    @contextmanager
    def changed(s: Scope) -> Iterator[tuple[Any, Dataset]]:
        with tool.snapshot(s) as (db, data):
            cat = replace(data.catalog, role_sources={r: "labels" for r in ROLES})
            yield db, replace(data, catalog=cat)

    assert replace(tool, snapshot=changed).schema() is None


def test_metadata_preserves_complete_typed_groups() -> None:
    primary = {FACT: ("Tenant", "No"), TARGET: ("Tenant", "Code")}
    kinds = {
        (FACT, "Tenant"): "CHAR",
        (FACT, "No"): "UUID",
        (FACT, "Dst"): "INTEGER",
        (TARGET, "Tenant"): "CHAR",
        (TARGET, "Code"): "INTEGER",
    }
    pairs = (("Tenant", "Tenant"), ("Dst", "Code"))
    assert candidate(FACT, TARGET, pairs, primary, kinds) == CompositeEdge(
        FACT, TARGET, tuple(sorted(pairs))
    )
    for invalid in (
        pairs[:1],
        pairs * 2,
        (("Tenant", "Tenant"), ("dst", "Code")),
        (("Tenant", "Code"), ("Dst", "Tenant")),
    ):
        with pytest.raises(Clarify):
            candidate(FACT, TARGET, invalid, primary, kinds)
    for bad in ("foo.bar", 'A"', "x;", "a" * 64):
        with pytest.raises(Clarify):
            ident(bad)


RAW = (Path(__file__).parent / "fixtures/semantic/deliveries.yaml").read_bytes()
REGISTRY = Registry(
    workspace_id="demo",
    dataset_id="fleet",
    database_id="logistics",
    fact=FACT,
    roles=(
        Relationship(
            "pickup", FACT, TARGET, (("Tenant", "Tenant"), ("Pickup", "Code")), "routes"
        ),
        Relationship(
            "destination",
            FACT,
            TARGET,
            (("Tenant", "Tenant"), ("Destination", "Code")),
            "routes",
            "business",
        ),
    ),
)


def bind(db: Any, registry: Registry = REGISTRY, raw: bytes = RAW) -> Dataset:
    return registry.bind(
        db,
        AutoOntologyCatalog(raw, database_id="logistics"),
        fields={**fields(), "tenant": Field(FACT, "Tenant", (), "CHAR", "dispatch")},
        sums={METRIC: Sum(FACT, ("Tenant", "ParcelNo"), "Qty", "parcels", "dispatch")},
    )


def test_duplicate_name_and_scope_fail_before_db() -> None:
    with pytest.raises(Clarify):
        bind(None, replace(REGISTRY, database_id="another"))
    with pytest.raises(Clarify):
        bind(None, replace(REGISTRY, roles=REGISTRY.roles * 2))


def pg_tool(db: Any) -> SemanticReports:
    data = bind(db)
    handoff = memory()
    choices = tuple(
        approve(handoff, db, data, r, p) for p in ("june", "july") for r in ROLES
    )

    @contextmanager
    def snapshot(scope: Scope) -> Iterator[tuple[Any, Dataset]]:
        yield db, bind(db)

    return SemanticReports(
        Router(policy, handoff), READER, snapshot, choices, ("tenant", "period")
    )


@pytest.mark.skipif(
    not os.getenv("SEOCHO_SEMANTIC_TEST_DSN"), reason="isolated PG fixture only"
)
def test_pg_snapshot() -> None:
    import psycopg

    with psycopg.connect(os.environ["SEOCHO_SEMANTIC_TEST_DSN"]) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        tool = with_terms(pg_tool(db))
        assert tool.schema()
        for period in ("june", "july"):
            for scope in (READER, SECOND):
                hint = replace(tool, scope=scope).suggest_role(
                    metric=METRIC, period=period, term="arrival area"
                )
                assert hint == {
                    "status": "confirmation_required",
                    "arguments": dict(
                        metric=METRIC, dimension="destination_region", period=period
                    ),
                }
        for role, expected in zip(
            ROLES, ([["East", 4], ["West", 1]], [["East", 1], ["West", 4]]), strict=True
        ):
            result = tool.query(
                metric=METRIC, dimension=role + "_region", period="june"
            )
            assert result["rows"] == expected
        pickup, dest = REGISTRY.roles
        with pytest.raises(Clarify, match="mandatory"):
            bind(
                db,
                replace(REGISTRY, roles=(pickup, replace(dest, basis="foreign_key"))),
            )
        with pytest.raises(Clarify, match="vetoed"):
            bind(db, raw=RAW.replace(b"join_verified: true", b"join_verified: false"))
        with pytest.raises(Clarify, match="verified business"):
            bind(db, raw=RAW.replace(b"join_verified: true", b"join_verified: null"))
        with pytest.raises(Clarify, match="grouped"):
            bind(
                db, replace(REGISTRY, roles=(replace(pickup, pairs=pickup.pairs[1:]),))
            )
        with pytest.raises(Clarify, match="primary"):
            bind(db, raw=RAW.replace(b"[Tenant, ParcelNo]", b"[ParcelNo]"))


def test_bounded_discovery_retains_prior_and_never_splits_a_role() -> None:
    from seocho.semantic_layer.relationships import fill_roles

    allowed = {
        "prior": Edge(FACT, "Pickup", TARGET, "Id"),
        "other": Edge(FACT, "Destination", TARGET, "Id"),
        "new": CompositeEdge(
            FACT, TARGET, (("Tenant", "Tenant"), ("Destination", "Code"))
        ),
    }
    assert fill_roles(allowed, ("prior",), ("new", "other")) == ("prior", "new")
    assert fill_roles(allowed, ("prior",), ("new", "prior", "other"), pair_limit=2) == (
        "prior",
        "other",
    )
    for prior in (("missing",), ("new", "new"), ("new", "prior", "other")):
        with pytest.raises(Clarify):
            fill_roles(allowed, prior, ())


def test_valid_but_guessed_role_cannot_execute(tool: SemanticReports) -> None:
    def forbidden(scope: Scope) -> Any:
        pytest.fail("no data access before independent confirmation")

    advisory = replace(tool, snapshot=forbidden)
    raw = json.dumps(dict(metric=METRIC, dimension="destination_region", period="june"))
    assert advisory.invoke(raw) == {"status": "confirmation_required"}
    assert advisory.invoke(raw, confirmed=tool.reports[0]) == DENIED
    assert (
        advisory.invoke(raw, confirmed=replace(tool.reports[1], key="stale")) == DENIED
    )
    assert advisory.invoke(raw[:-1] + ', "confirmed":true}') == DENIED


@pytest.fixture
def pg() -> Callable[..., Any]:
    from unittest.mock import MagicMock

    def pg(kind: str = "bpchar") -> Any:
        db = MagicMock(autocommit=False)
        cursor = db.cursor.return_value
        cursor.fetchone.side_effect = [
            ("on", "repeatable read"),
            ("semantic_fixture",),
            ("on", "repeatable read"),
            ("on", "repeatable read"),
        ]
        ledger = [
            ("Tenant", kind, True),
            ("ParcelNo", "int4", True),
            ("Batch", "text", False),
            ("Pickup", kind, False),
            ("Destination", kind, False),
            ("Qty", "int4", False),
        ]
        directory = [
            ("Tenant", kind, True),
            ("Code", kind, True),
            ("Zone", "text", False),
        ]
        cursor.fetchall.side_effect = [
            [
                (
                    "semantic_fixture",
                    "public",
                    FACT,
                    "public",
                    TARGET,
                    ["Tenant", "Pickup"],
                    ["Tenant", "Code"],
                    True,
                )
            ],
            directory,
            ledger,
            ledger,
            directory,
        ]
        return db

    return pg


def test_reviewed_definitions_scope_registry_reuse(pg: Callable[..., Any]) -> None:
    import yaml

    # Review only pickup. Changes to destination must not evict its approval.
    pickup = replace(REGISTRY, roles=REGISTRY.roles[:1])
    reviewed = {"pickup": "dispatch/7"}
    scoped = fields()
    del scoped["destination_region"]

    def version(raw: bytes, refs: dict[str, str] | None) -> str:
        return pickup.bind(
            pg(),
            AutoOntologyCatalog(raw, database_id="logistics"),
            fields=scoped,
            sums={
                METRIC: Sum(FACT, ("Tenant", "ParcelNo"), "Qty", "parcels", "dispatch")
            },
            reviewed_definitions=refs,
        ).catalog.version

    previous = version(RAW, reviewed)
    doc = yaml.safe_load(RAW)
    doc["data_layer"]["joins"].pop()
    other = yaml.safe_dump(doc).encode()
    assert version(other, None) != version(RAW, None)
    assert version(other, reviewed) == previous != version(RAW, None)
    assert version(RAW, {"pickup": "dispatch/8"}) != previous
    for refs in (
        {},
        {"pickup": ""},
        {"destination": "dispatch/7"},
        {"pickup": "v1", "extra": "v2"},
    ):
        with pytest.raises(Clarify, match="definition"):
            version(RAW, refs)
    pair = doc["semantic_layer"]["semantic_fks"][0]
    pair["join_verified"] = None
    assert version(yaml.safe_dump(doc).encode(), reviewed) != previous
    pair["use_in_join_paths"] = False
    with pytest.raises(Clarify, match="vetoed"):
        version(yaml.safe_dump(doc).encode(), reviewed)


def test_registered_pg_contract_without_service(pg: Callable[..., Any]) -> None:
    import yaml

    doc = yaml.safe_load(RAW)
    first, second = doc["data_layer"]["foreign_keys"]
    first["constraint_name"] = second["constraint_name"] = "fk_pickup"
    bind(pg(), raw=yaml.safe_dump(doc).encode())
    second["constraint_name"] = "other"
    with pytest.raises(Clarify, match="mandatory"):
        bind(pg(), raw=yaml.safe_dump(doc).encode())

    db = pg()
    data = bind(db)
    assert data.catalog.version != bind(pg("text")).catalog.version
    lookup = Lookup(
        data.catalog.version,
        (Column(TARGET, "Zone", ("destination",)),),
        ((Column(FACT, "Tenant", ()), "A"),),
        METRIC,
        "parcels",
    )
    plan = resolve(data, lookup)
    bound = compile_plan(
        db, data, plan, (("destination_region", "TEXT"), (METRIC, "INTEGER"))
    )
    assert 'a0."Destination" = a1."Code"' in bound.sql
    assert 'a0."Tenant" = a1."Tenant"' in bound.sql
    assert 'a0."ParcelNo" IS NULL' in bound.guard and 'a1."Code" IS NULL' in bound.guard
    assert "pg_catalog.bpchar" in bound.sql and bound.args == ("A",)
    with pytest.raises(Clarify, match="vetoed"):
        bind(pg(), raw=RAW.replace(b"join_verified: true", b"use_in_join_paths: false"))


@pytest.mark.parametrize("unknown", [None, 99])
def test_unmatched_role_cannot_disappear_behind_filter(unknown: int | None) -> None:
    from seocho.semantic_layer.verified_sql import Plan, _execute

    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE visits(id INTEGER PRIMARY KEY, hub INTEGER, qty INTEGER);
            CREATE TABLE hubs(id INTEGER PRIMARY KEY, zone TEXT);
            INSERT INTO hubs VALUES(1,'East');
            INSERT INTO visits VALUES(1,1,2);
        """)
        db.execute("INSERT INTO visits VALUES(2,?,3)", (unknown,))
        db.commit()
        db.executescript("PRAGMA query_only=ON; BEGIN;")
        cat = Catalog(
            "v1",
            {"arrival": Edge("visits", "hub", "hubs", "id")},
            {"area": Field("hubs", "zone", ("arrival",), "TEXT", "labels")},
            {"visits": Sum("visits", "id", "qty", "parcels", "dispatch")},
            {"arrival": "routes"},
        )
        data = Dataset("demo", "fleet", "visits", "id", cat)
        plan = Plan("v1", ("area",), (("area", "East"),), "visits", "parcels")
        bound = compile_plan(db, data, plan, (("area", "TEXT"), ("visits", "INTEGER")))
        with pytest.raises(Clarify):
            _execute(db, bound)
    finally:
        db.close()


def with_terms(tool: SemanticReports) -> SemanticReports:
    from seocho.semantic_layer.semantic_reports import RoleTerms

    reports = tuple(
        replace(
            report,
            role_terms=RoleTerms((role,), (alias, "region")),
        )
        for report in tool.reports
        for role, alias in zip(ROLES, ("origin area", "arrival area"), strict=True)
        if report.labels()[1] == role + "_region"
    )
    return replace(tool, reports=reports)


def test_role_suggestion_uses_the_readers_own_review(tool: SemanticReports) -> None:
    first = with_terms(tool)
    second = replace(first, scope=SECOND)
    for reader in (first, second):
        for term, dimension in (
            ("ORIGIN area", "pickup_region"),
            ("arrival area", "destination_region"),
        ):
            suggestion = reader.suggest_role(metric=METRIC, period="june", term=term)
            args = dict(metric=METRIC, dimension=dimension, period="june")
            assert suggestion == dict(status="confirmation_required", arguments=args)
            assert reader.invoke(json.dumps(args)) == {
                "status": "confirmation_required"
            }
    assert first.router.memory
    first.router.memory.withdraw(CHECKER, first.reports[0].key)
    assert (
        second.suggest_role(metric=METRIC, period="june", term="origin area") == DENIED
    )
    assert second.suggest_role(metric=METRIC, period="june", term="region") == {
        "status": "clarification_required"
    }


def test_role_terms_never_guess_a_path_or_execute_on_a_guess(
    tool: SemanticReports,
) -> None:
    def forbidden(scope: Scope) -> Any:
        pytest.fail("no access on ambiguous or unknown input")

    reader = replace(with_terms(tool), snapshot=forbidden)
    request = dict(metric=METRIC, period="june")
    for term in ("region", "area", "not origin area", "origin area or arrival area"):
        assert reader.suggest_role(**request, term=term) == {
            "status": "clarification_required"
        }
    assert reader.suggest_role(**request, term="x" * 257) == DENIED
    assert reader.suggest_role(metric=METRIC, period="july", term="arrival area") == {
        "status": "clarification_required"
    }
    assert (
        reader.invoke(
            json.dumps(dict(**request, dimension="pickup_region")),
            confirmed=reader.reports[1],
        )
        == DENIED
    )


def test_role_terms_reject_substitution_and_recheck_policy(
    tool: SemanticReports,
) -> None:
    reader = with_terms(tool)
    a, b = reader.reports
    request = dict(metric=METRIC, period="june", term="origin area")
    assert a.role_terms
    for altered in (
        replace(reader, scope=replace(SECOND, workspace_id="elsewhere")),
        replace(reader, required_filters=("period", "tenant")),
        replace(
            reader,
            reports=(
                replace(a, role_terms=replace(a.role_terms, path=("destination",))),
                b,
            ),
        ),
        replace(reader, reports=(replace(a, key=b.key), b)),
        replace(
            reader,
            router=replace(
                reader.router, policy=lambda s: Access("v2", policy(s).sources)
            ),
        ),
    ):
        assert altered.suggest_role(**request) == DENIED


@pytest.mark.parametrize(
    "path,aliases",
    [
        ((), ("from",)),
        (("pickup",), ()),
        (("pickup",), ("",)),
        (("pickup",), ("origin",) * 33),
        (("pickup",) * 9, ("origin",)),
    ],
)
def test_bound_private_role_terms(
    path: tuple[str, ...], aliases: tuple[str, ...]
) -> None:
    from seocho.semantic_layer.semantic_reports import RoleTerms

    with pytest.raises((ValueError, Clarify)):
        RoleTerms(path, aliases)


def test_suggestion_is_not_transferable_consent(tool: SemanticReports) -> None:
    reader = with_terms(tool)
    hint = reader.suggest_role(metric=METRIC, period="june", term="arrival area")
    assert hint["status"] == "confirmation_required"
    args = json.dumps(hint["arguments"])
    assert "arrival area" not in json.dumps(reader.schema())
    second = replace(reader, scope=SECOND)
    assert second.invoke(args) == {"status": "confirmation_required"}
    assert second.invoke(args, confirmed=second.reports[0]) == DENIED
    assert second.invoke(args, confirmed=second.reports[1])["rows"] == [
        ["East", 1],
        ["West", 4],
    ]
    assert reader.router.memory
    reader.router.memory.withdraw(CHECKER, reader.reports[1].key)
    assert second.invoke(args, confirmed=second.reports[1]) == DENIED


def test_casefold_collision_across_paths_never_uses_menu_order(
    tool: SemanticReports,
) -> None:
    from seocho.semantic_layer.semantic_reports import RoleTerms

    pickup, destination = tool.reports
    choices = (
        replace(pickup, role_terms=RoleTerms(("pickup",), ("Straße",))),
        replace(destination, role_terms=RoleTerms(("destination",), ("STRASSE",))),
    )
    for menu in (choices, choices[::-1]):
        assert replace(tool, reports=menu).suggest_role(
            metric=METRIC, period="june", term="strasse"
        ) == {"status": "clarification_required"}
    stale = replace(pickup, role_terms=RoleTerms(("hub", "pickup"), ("area",)))
    reader = replace(tool, reports=(stale,))
    assert reader.suggest_role(metric=METRIC, period="june", term="area") == DENIED
    assert reader.schema() is None
