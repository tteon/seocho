"""Reviewed functional paths, independent of any language model or graph service."""

import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import pytest

from seocho.memory.agent.types import Access, Binding, MetricRequest, Scope
from seocho.semantic_layer.inference import Entity, InferenceMetric, Program
from seocho.semantic_layer.path_audit import Fact, audit_paths, find_alternatives
from seocho.semantic_layer.role_sql import Clarify, Edge

MODEL = Program(
    "orders",
    {
        "orders": Entity("Order", "id", "INTEGER"),
        "customers": Entity("Customer", "id", "INTEGER"),
        "countries": Entity("Country", "id", "TEXT"),
        "zones": Entity("Zone", "id", "TEXT"),
    },
    {
        "customer": Edge("orders", "buyer", "customers", "id"),
        "buyer_country": Edge("customers", "country", "countries", "id"),
        "shipping": Edge("orders", "destination", "countries", "id"),
        "zone": Edge("countries", "zone", "zones", "id"),
    },
    {
        "buyer_zone": ("home", "zone"),
        "shipping_zone": ("shipping", "zone"),
        "home": ("customer", "buyer_country"),
    },
)
SCOPE = Scope("ws", "reader", "agent", "turn")


def request(relation: str = "buyer_zone", entity: str = "7") -> MetricRequest:
    return MetricRequest(
        SCOPE, MODEL.resolve(relation).metric, relation, "source", entity, "pin", "1"
    )


def allow(scope: Scope) -> Access:
    return Access("1", frozenset({"rows"}))


class Host:
    def __init__(self, db: sqlite3.Connection) -> None:
        self.db = db
        self.model = MODEL
        self.reads = 0
        routes = tuple(
            Binding(name, "source", (f"{name} {{entity}}",), MODEL.resolve(name).metric)
            for name in MODEL.rules
        )
        self.plugin = InferenceMetric(
            "ws", "sales", "rows", "pin", routes, allow, self.snapshot
        )

    @contextmanager
    def snapshot(
        self, req: MetricRequest
    ) -> Iterator[tuple[sqlite3.Connection, Program]]:
        self.reads += 1
        yield self.db, self.model


@pytest.fixture
def host() -> Iterator[Host]:
    db = sqlite3.connect(":memory:")
    db.executescript("""
        CREATE TABLE orders(id INTEGER PRIMARY KEY, buyer INTEGER, destination TEXT);
        CREATE TABLE customers(id INTEGER PRIMARY KEY, country TEXT, alternate TEXT);
        CREATE TABLE countries(id TEXT PRIMARY KEY, zone TEXT);
        CREATE TABLE zones(id TEXT PRIMARY KEY);
        INSERT INTO orders VALUES (7,1,'CA'),(8,1,'ZZ');
        INSERT INTO customers VALUES (1,'US','CA');
        INSERT INTO countries VALUES ('US','A'),('CA','A'),('ZZ',NULL);
        INSERT INTO zones VALUES ('A');
        PRAGMA query_only=ON;
        BEGIN;
    """)
    try:
        yield Host(db)
    finally:
        db.close()


def test_only_requested_path_runs_and_replay_checks_intermediate_keys(
    host: Host,
) -> None:
    log: list[str] = []
    host.db.set_trace_callback(log.append)
    req = request("shipping_zone")
    first = host.plugin.evaluate(req)
    assert first and first.value == "Zone/A"
    assert first.evidence == "Order/7 > shipping > Country/CA > zone > Zone/A"
    assert all("customers" not in q for q in log)
    assert host.plugin.current(req, first)
    host.db.executescript(
        "PRAGMA query_only=OFF; UPDATE orders SET destination='US'; PRAGMA query_only=ON; BEGIN;"
    )
    again = host.plugin.evaluate(req)
    assert again and again.value == first.value and again.revision != first.revision
    assert not host.plugin.current(req, first)


def test_missing_target_is_local_to_that_role(host: Host) -> None:
    result = host.plugin.evaluate(request(entity="8"))
    assert (
        result
        and result.evidence
        == "Order/8 > customer > Customer/1 > buyer_country > Country/US > zone > Zone/A"
    )
    assert host.plugin.evaluate(request("shipping_zone", "8")) is None
    assert host.plugin.evaluate(request(entity="9")) is None


@pytest.mark.parametrize("key", ["007", "7 OR 1=1", "-0", "٧", "9223372036854775808"])
def test_reject_noncanonical_key(host: Host, key: str) -> None:
    assert host.plugin.evaluate(request(entity=key)) is None


def test_stale_grants_or_unreviewed_routes_never_open_snapshot(host: Host) -> None:
    req = request()
    for bad in (
        replace(req, scope=replace(SCOPE, workspace_id="other")),
        replace(req, pin="old"),
        replace(req, policy_version="old"),
        replace(req, anchor="target"),
        request("shipping"),
        replace(req, metric="other"),
    ):
        with pytest.raises(PermissionError):
            host.plugin.evaluate(bad)
    denied = replace(host.plugin, policy=lambda _: Access("1", frozenset()))
    with pytest.raises(PermissionError):
        denied.evaluate(req)
    assert not host.reads


def test_revocation_during_read(host: Host) -> None:
    def policy(scope: Scope) -> Access:
        return allow(scope) if not host.reads else Access("2", frozenset())

    with pytest.raises(PermissionError):
        replace(host.plugin, policy=policy).evaluate(request())


def test_reject_writable_snapshot(host: Host) -> None:
    host.db.execute("PRAGMA query_only=OFF")
    assert host.plugin.evaluate(request()) is None


@pytest.mark.parametrize("rename", [False, True])
def test_no_shipping_fallback_when_buyer_edge_disappears(
    host: Host, rename: bool
) -> None:
    edges = dict(MODEL.edges)
    removed = edges.pop("buyer_country")
    if rename:
        edges["buyer_region"] = removed
    host.model = replace(MODEL, edges=edges)
    with pytest.raises(Clarify, match="invalid path binding"):
        host.model.resolve("home")
    assert host.plugin.evaluate(request("home")) is None
    assert host.plugin.evaluate(request("shipping_zone"))


def test_same_name_new_key_requires_review_and_recompilation(host: Host) -> None:
    req = request("home")
    old = host.plugin.evaluate(req)
    assert old and old.value == "Country/US"
    edges = dict(reversed(list(MODEL.edges.items())))
    host.model = replace(MODEL, edges=edges)
    assert host.plugin.current(req, old)
    edges["buyer_country"] = replace(edges["buyer_country"], key="alternate")
    new = host.model.resolve("home")
    assert new.metric != req.metric
    assert host.model.resolve("shipping_zone") == MODEL.resolve("shipping_zone")
    assert host.plugin.evaluate(req) is None
    routes = (Binding("home", "source", ("home {entity}",), new.metric),)
    approved = replace(host.plugin, pin="v2", routes=routes)
    result = approved.evaluate(replace(req, pin="v2", metric=new.metric))
    assert result and result.value == "Country/CA" and result.revision != old.revision


@pytest.mark.parametrize(
    "body", [("home", "shipping"), ("missing", "shipping"), ("customer", "shipping")]
)
def test_invalid_program(body: tuple[str, str]) -> None:
    bad = replace(MODEL, rules={"home": body})
    with pytest.raises(Clarify):
        bad.resolve("home")


def test_reject_overlapping_names_and_unsupported_keys() -> None:
    with pytest.raises(Clarify):
        replace(MODEL, rules={"shipping": ("customer", "buyer_country")}).resolve(
            "shipping"
        )
    for key in ("alias", "id; DROP TABLE orders"):
        changed = replace(MODEL.edges["shipping"], ref=key)
        with pytest.raises(Clarify):
            replace(MODEL, edges={**MODEL.edges, "shipping": changed}).resolve(
                "shipping"
            )


def test_graph_reveals_a_false_shortcut_even_when_zones_agree() -> None:
    facts: list[Fact] = [
        (7, "customer", 1),
        (1, "buyer_country", "US"),
        (7, "shipping", "CA"),
        ("US", "zone", "A"),
        ("CA", "zone", "A"),
    ]
    report = audit_paths(
        MODEL, reversed(facts), entity=7, observed="shipping", proposed="home"
    )
    assert report.status == "counterexample"
    assert report.proposed == tuple(facts[:2]) and report.observed == (facts[2],)
    assert (
        audit_paths(
            MODEL, facts, entity=7, observed="shipping_zone", proposed="buyer_zone"
        ).status
        == "agreement"
    )
    assert (
        audit_paths(
            MODEL, facts[:-1], entity=7, observed="shipping_zone", proposed="buyer_zone"
        ).status
        == "unknown"
    )
    bad: list[Fact] = [*facts, (7, "shipping", "DE")]
    conflict = audit_paths(
        MODEL, bad, entity=7, observed="shipping_zone", proposed="buyer_zone"
    )
    assert conflict.status == "nonfunctional"
    assert conflict.observed == (facts[2], bad[-1])
    assert (
        audit_paths(
            MODEL,
            reversed(bad),
            entity=7,
            observed="shipping_zone",
            proposed="buyer_zone",
        )
        == conflict
    )


def test_graph_rejects_derived_edges_wrong_types_and_partial_scans() -> None:
    for facts in (
        [(1, "home", "CA")],
        [(True, "shipping", "CA")],
        [(1, "shipping", "CA")] * 4097,
    ):
        with pytest.raises(Clarify):
            audit_paths(MODEL, facts, entity=1, observed="shipping", proposed="home")
    with pytest.raises(Clarify):
        audit_paths(MODEL, [], entity=1, observed="shipping", proposed="buyer_zone")


def test_discovery_does_not_need_a_derived_rule_or_the_original_value() -> None:
    model = replace(MODEL, rules={})
    facts: list[Fact] = [
        (7, "customer", 7),
        (7, "buyer_country", "US"),
        (7, "shipping", "CA"),
    ]
    assert find_alternatives(model, facts, entity=7, observed="shipping") == (
        tuple(facts[:2]),
    )
    assert find_alternatives(model, facts[:2], entity=7, observed="shipping") == (
        tuple(facts[:2]),
    )
    # A numeric order ID alone cannot reach another customer's registration.
    assert find_alternatives(model, facts[1:], entity=7, observed="shipping") == ()


def test_discovery_cannot_silently_truncate_a_dense_graph() -> None:
    edges = {**MODEL.edges, **{f"role{i}": MODEL.edges["customer"] for i in range(65)}}
    facts: list[Fact] = [(7, f"role{i}", 1) for i in range(65)] + [
        (1, "buyer_country", str(i)) for i in range(65)
    ]
    with pytest.raises(Clarify, match="search budget"):
        find_alternatives(
            replace(MODEL, edges=edges), facts, entity=7, observed="shipping"
        )


def test_long_chain_abstains_instead_of_dropping_evidence() -> None:
    edges = {
        f"link{i}": Edge(f"t{i}", "foreign_id", f"t{i + 1}", "id") for i in range(8)
    }
    entities = {f"t{i}": Entity(f"Node{i}", "id", "INTEGER") for i in range(9)}
    rules = {
        f"hop{i}": (f"hop{i - 1}" if i > 2 else "link0", f"link{i - 1}")
        for i in range(2, 9)
    }
    model = Program("t0", entities, edges, rules)
    assert len(model.resolve("hop7").steps) == 7
    with pytest.raises(Clarify):
        model.resolve("hop8")


def test_text_anchor_is_bound_and_must_match_the_projected_identity(host: Host) -> None:
    host.db.executescript("""
        PRAGMA query_only=OFF;
        CREATE TABLE parcels(id TEXT COLLATE NOCASE PRIMARY KEY, destination TEXT);
        INSERT INTO parcels VALUES ('Box', 'CA'), ('x'' OR 1=1 --', 'US');
        PRAGMA query_only=ON;
        BEGIN;
    """)
    host.model = replace(
        MODEL,
        root="parcels",
        entities={**MODEL.entities, "parcels": Entity("Parcel", "id", "TEXT")},
        edges={"shipping": Edge("parcels", "destination", "countries", "id")},
        rules={},
    )
    metric = host.model.resolve("shipping").metric
    plugin = replace(
        host.plugin, routes=(Binding("shipping", "source", ("ship {entity}",), metric),)
    )
    req = replace(request("shipping", "box"), metric=metric)
    assert plugin.evaluate(req) is None
    result = plugin.evaluate(replace(req, entity="x' OR 1=1 --"))
    assert result and result.value == "Country/US"
    assert result.evidence == "Parcel/x%27%20OR%201%3D1%20-- > shipping > Country/US"


def test_oversized_or_null_proofs_never_return_a_partial_answer(host: Host) -> None:
    host.db.executescript("""
        PRAGMA query_only=OFF;
        UPDATE customers SET country='unmapped';
        INSERT INTO zones VALUES (hex(zeroblob(150)));
        UPDATE countries SET zone=hex(zeroblob(150));
        PRAGMA query_only=ON;
        BEGIN;
    """)
    assert host.plugin.evaluate(request()) is None
    assert host.plugin.evaluate(request("shipping_zone")) is None


ROUTES = Program(
    "Route",
    {"Route": Entity("Route", "Id", "CHAR"), "Depot": Entity("Depot", "Id", "CHAR")},
    {
        "origin": Edge("Route", "Origin", "Depot", "Id"),
        "arrival": Edge("Route", "Destination", "Depot", "Id"),
    },
    {},
)


def test_graph_padded_char_identities_are_canonical_only_for_char() -> None:
    facts = [("A  ", "origin", "X "), ("A", "arrival", "X")]
    result = audit_paths(
        ROUTES, facts, entity="A", observed="origin", proposed="arrival"
    )
    assert result.status == "agreement"
    assert result.observed == (("A", "origin", "X"),)
    assert find_alternatives(ROUTES, facts, entity="A", observed="origin") == (
        (("A", "arrival", "X"),),
    )
    text_routes = replace(
        ROUTES,
        entities={t: replace(e, kind="TEXT") for t, e in ROUTES.entities.items()},
    )
    assert (
        audit_paths(
            text_routes, facts, entity="A", observed="origin", proposed="arrival"
        ).status
        == "unknown"
    )
    for invalid in ("   ", " X", "X\t "):
        with pytest.raises(ValueError):
            find_alternatives(
                ROUTES, [("A", "arrival", invalid)], entity="A", observed="origin"
            )


@pytest.mark.skipif(
    not os.getenv("SEOCHO_SEMANTIC_TEST_DSN"), reason="isolated PG fixture only"
)
def test_pg_char_inference_round_trip() -> None:
    import psycopg

    @contextmanager
    def snapshot(req: MetricRequest) -> Iterator[tuple[psycopg.Connection, Program]]:
        with psycopg.connect(os.environ["SEOCHO_SEMANTIC_TEST_DSN"]) as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
            yield db, ROUTES

    metric = ROUTES.resolve("origin").metric
    route = Binding("origin", "source", ("origin {entity}",), metric)
    plugin = InferenceMetric(
        "ws", "deliveries", "rows", "pin", (route,), allow, snapshot
    )
    req = MetricRequest(SCOPE, metric, "origin", "source", "A", "pin", "1")
    result = plugin.evaluate(req)
    assert result and result.value == "Depot/X"
    assert result.evidence == "Route/A > origin > Depot/X"
    assert plugin.current(req, result)
    assert plugin.evaluate(replace(req, entity="A  ")) is None
