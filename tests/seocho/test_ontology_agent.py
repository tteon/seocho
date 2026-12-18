"""Ontology definitions, temporal claims, graph proof and private work."""

from dataclasses import replace
from datetime import datetime, timezone
from typing import Any
import pytest

from seocho.ontology import NodeDef, Ontology, P, RelDef
from seocho.memory.agent import (
    Access,
    Binding,
    InMemoryJournal,
    InMemoryGraph,
    OntologyAgent,
    Scope,
)

ALICE = Scope("alpha", "alice", "analyst", "one")
ADMIN = replace(ALICE, subject="admin")
BOB = replace(ALICE, subject="bob")
GRANT = Access(
    "policy-1",
    frozenset({"charter", "directory", "board", "ao"}),
    write=True,
    propose=True,
    notes=True,
)
ROUTES = (Binding("CEO_OF", "target", ("Who leads {entity}?", "{entity} 대표는?")),)
Q = "Who leads Acme?"
JAN = datetime(2026, 1, 1, tzinfo=timezone.utc)
FEB = JAN.replace(month=2)


def vocabulary(
    version: str = "1.0.0", description: str = "Registered executive"
) -> Ontology:
    return Ontology(
        "org",
        version=version,
        nodes={
            "Person": NodeDef(properties={"name": P(str, unique=True)}),
            "Company": NodeDef(
                description="Business",
                aliases=["기업"],
                properties={"name": P(str, unique=True)},
            ),
        },
        relationships={
            "CEO_OF": RelDef(
                source="Person",
                target="Company",
                description=description,
                aliases=["대표", "CEO"],
                properties={"stake": P(float, value_range=(0, 1), aliases=["share"])},
            ),
            "FOUNDED": RelDef(
                source="Person", target="Company", description="Established"
            ),
        },
    )


def access(scope: Scope) -> Access:
    return replace(GRANT, review=scope.subject == "admin")


def publish(
    a: OntologyAgent, schema: Ontology, *, start: datetime = JAN, routes: tuple = ROUTES
) -> Any:
    candidate = a.ontology.propose(
        ALICE, schema, routes, source="charter", span="section 1", valid_from=start
    )
    return a.ontology.approve(ADMIN, candidate)


def remember(a: OntologyAgent, value: str = "Alex", **kw: Any) -> Any:
    opts = dict(source="directory", span="line1", request_id=value, valid_from=JAN)
    return a.remember(ALICE, "CEO_OF", "target", "Acme", value, **(opts | kw))


def fresh() -> OntologyAgent:
    a = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
    publish(a, vocabulary())
    return a


def test_recall_memory_by_alias_pending_not_live_and_cas() -> None:
    a = fresh()
    old = a.ontology.recall(ALICE)
    assert old.lookup("대표")[0].name == "CEO_OF"
    assert old.lookup("기업")[0].kind == "concept"
    assert old.source == "charter" and old.span == "section 1"
    assert old.schema.relationships["CEO_OF"].properties["stake"].value_range == (
        0.0,
        1.0,
    )
    schema = vocabulary("2.0.0", "Acting head")
    one = a.ontology.propose(
        ALICE, schema, ROUTES, source="board", span="page 3", valid_from=FEB
    )
    two = a.ontology.propose(
        ALICE,
        vocabulary("2.1.0"),
        ROUTES,
        source="board",
        span="page 4",
        valid_from=FEB,
    )
    assert a.ontology.inspect(ADMIN, one).lookup("CEO")[0].description == "Acting head"
    assert a.ontology.recall(BOB).version == "1.0.0"
    with pytest.raises(PermissionError):
        a.ontology.approve(ALICE, one)
    new = a.ontology.approve(ADMIN, one)
    assert new.version == "2.0.0" and new.pin != old.pin
    with pytest.raises(ValueError):
        a.ontology.approve(ADMIN, two)
    assert a.ontology.recall(ALICE, valid_at=JAN).pin == old.pin
    assert a.ontology.recall(ALICE, known_at=old.sequence).pin == old.pin
    assert a.ontology.recall(ALICE).lookup("대표")[0].description == "Acting head"
    assert a.ontology.recall(replace(ALICE, workspace_id="beta")) is None
    with pytest.raises(PermissionError):
        a.ontology.inspect(replace(ADMIN, workspace_id="beta"), one)


def test_meaning_is_pinned_reorder_is_cosmetic_and_revalidation_is_explicit() -> None:
    a = fresh()
    original = a.ontology.recall(ALICE)
    fact = remember(a)
    a.sync("alpha")
    update = vocabulary("1.0.1")
    edge = update.relationships["CEO_OF"]
    edge.aliases.reverse()
    edge.degree_hint = {"out": 12}
    assert publish(a, update).pin == original.pin
    edge.aliases.append("사장")
    update.version = "1.1.0"
    publish(a, update)
    assert a.ask(ALICE, Q).value == "Alex"
    next_schema = vocabulary("2.0.0", "Acting head")
    publish(a, next_schema, start=FEB)
    assert a.ask(ALICE, Q).status == "needs_revalidation"
    with pytest.raises(PermissionError):
        remember(a, request_id="override", valid_from=FEB, replaces=(fact.revision,))
    assert a.ask(ALICE, Q, known_at=fact.sequence).value == "Alex"
    assert a.ask(ALICE, Q, valid_at=JAN).value == "Alex"
    a.revalidate(
        ADMIN,
        "CEO_OF",
        "target",
        "Acme",
        fact.revision,
        source="board",
        span="p2",
        request_id="review-2",
        valid_from=FEB,
    )
    assert a.ask(ALICE, Q).status == "stale"
    a.sync("alpha")
    answer = a.ask(BOB, "Acme 대표는?")
    assert answer.value == "Alex" and "board" in answer.receipt.usage.provenance_refs
    assert answer.receipt.ontology_version.endswith(a.ontology.recall(ALICE).pin)
    assert a.ask(BOB, Q, valid_at=JAN).value == "Alex"


def test_allowed_read_temporal_conflict_edit_and_archive() -> None:
    a = fresh()
    first = remember(a)
    assert remember(a) == first
    with pytest.raises(ValueError):
        remember(a, "X", request_id="Alex")
    assert a.ask(ALICE, Q).status == "stale"
    a.sync("alpha")
    assert a.ask(ALICE, Q).value == "Alex"
    second = remember(a, "Jane", source="board", valid_from=FEB)
    assert a.ask(ALICE, Q).status == "conflict"
    remember(
        a,
        "Jane",
        request_id="resolve",
        source="board",
        valid_from=FEB,
        replaces=(first.revision, second.revision),
    )
    assert a.ask(ALICE, Q).status == "stale"
    a.sync("alpha")
    latest = a.ask(ALICE, Q)
    assert latest.value == "Jane" and latest.receipt.usage.provenance_refs == (
        "charter",
        "board",
    )
    assert a.ask(BOB, Q, reference=latest.receipt.answer_id).value == "Jane"
    assert a.ask(BOB, Q, reference="invented").status == "unsupported"
    assert a.ask(ALICE, Q, valid_at=JAN).value == "Alex"
    assert a.ask(ALICE, Q, known_at=first.sequence).value == "Alex"
    a.archive(ADMIN, "CEO_OF", "target", "Acme", request_id="archive")
    assert a.ask(ALICE, Q, known_at=first.sequence).value is None
    assert a.ask(ALICE, Q, reference=latest.receipt.answer_id).receipt is None
    a.sync("alpha")
    assert not a.graph.paths


def test_work_private_denials_and_ambiguous_question() -> None:
    a = fresh()
    a.note(ALICE, "Acme")
    for field in ("subject", "workspace_id", "session_id", "agent_id"):
        assert a.context(replace(ALICE, **{field: "other"})).note == ""
    assert a.context(ALICE).policy_version == "policy-1"
    with pytest.raises(ValueError):
        a.note(ALICE, "A" * 5000)
    assert a.ask(ALICE, "MATCH (n) DELETE n").status == "unsupported"
    assert a.ask(ALICE, "Who founded Acme?").value is None
    with pytest.raises(ValueError):
        a.remember(
            ALICE,
            "FOUNDED",
            "target",
            "Acme",
            "X",
            source="board",
            span="p",
            request_id="f",
        )
    with pytest.raises(PermissionError):
        remember(a, source="secret")
    remember(a)
    a.sync("alpha")
    assert a.ask(ALICE, "Who leads @focus?").value == "Alex"
    assert a.ask(BOB, "Who leads @focus?").value is None
    a.note(ALICE, "")
    assert a.context(ALICE).note == ""


def test_revoked_during_graph_read_and_competing_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    a = fresh()
    remember(a)
    a.sync("alpha")
    read = a.graph.read

    def revoke(*args: Any) -> Any:
        result = read(*args)
        a.access = lambda scope: replace(GRANT, sources=frozenset({"charter"}))
        return result

    monkeypatch.setattr(a.graph, "read", revoke)
    assert a.ask(ALICE, Q).receipt is None
    a.access = access

    def correct(*args: Any) -> Any:
        result = read(*args)
        remember(a, "Jane", replaces=(1,))
        return result

    monkeypatch.setattr(a.graph, "read", correct)
    assert a.ask(ALICE, Q).status == "stale"


def test_incremental_learning_and_history() -> None:
    a = fresh()
    remember(a)
    a.sync("alpha")
    candidate = a.ontology.teach(
        ALICE,
        "CEO_OF",
        alias="chief",
        question="CEO at {entity}?",
        anchor="target",
        source="board",
        span="p4",
        version="1.1.0",
        valid_from=FEB,
    )
    assert not a.ontology.recall(ALICE).lookup("chief")
    a.ontology.approve(ADMIN, candidate)
    assert a.ask(ALICE, "CEO at Acme?").value == "Alex"
    assert [v.version for v in a.ontology.timeline(ALICE, "CEO_OF")] == [
        "1.0.0",
        "1.1.0",
    ]
    a.access = lambda s: replace(GRANT, sources=frozenset({"board"}))
    with pytest.raises(PermissionError):
        a.ontology.recall(ALICE)


def test_api_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from runtime.identity import PrincipalMiddleware, issue_token
    from runtime.ontology_agent_api import build_ontology_agent_router

    monkeypatch.setenv("SEOCHO_AUTH_MODE", "token")
    secret = "a" * 40
    monkeypatch.setenv("SEOCHO_AUTH_SECRET", secret)
    app = fastapi.FastAPI()
    app.add_middleware(PrincipalMiddleware)
    a = fresh()
    app.include_router(
        build_ontology_agent_router(a, lambda p: replace(ALICE, subject=p.subject))
    )
    client = TestClient(app)

    def headers(ws: str) -> dict:
        token = issue_token(secret, subject="alice", role="user", workspace_id=ws)
        return {"Authorization": "Bearer " + token}

    url = "/api/ontology-agent/ask"
    assert client.post(url, json={"question": Q}).status_code in (401, 403)
    assert (
        client.post(url, json={"question": Q}, headers=headers("beta")).status_code
        == 403
    )
    assert (
        client.post(
            url, json={"question": Q, "role": "admin"}, headers=headers("alpha")
        ).status_code
        == 422
    )
    remember(a)
    a.sync("alpha")
    assert (
        client.post(url, json={"question": Q}, headers=headers("alpha")).json()["value"]
        == "Alex"
    )


def test_default_start_is_persisted_once_even_across_schema_changes() -> None:
    a = fresh()
    first = remember(a, valid_from=None)
    a.sync("alpha")
    assert a.ask(ALICE, Q).value == "Alex"
    assert a.ask(ALICE, Q, valid_at=JAN).value is None
    update = vocabulary("1.1.0")
    update.relationships["CEO_OF"].aliases.append("leader")
    publish(a, update)
    assert remember(a, valid_from=None) == first
    with pytest.raises(ValueError):
        remember(a)
    with pytest.raises(ValueError):
        remember(a, valid_from=None, span="different")
    with pytest.raises(ValueError):
        remember(a, valid_from=None, valid_until=JAN, request_id="expired")


def test_revalidation_cannot_extend_or_restore_old_evidence() -> None:
    a = fresh()
    end = FEB.replace(month=3)
    first = remember(a, valid_until=end)
    publish(a, vocabulary("2.0.0", "Acting head"), start=FEB)

    def review(key: str, at: datetime = FEB) -> Any:
        return a.revalidate(
            ADMIN,
            "CEO_OF",
            "target",
            "Acme",
            first.revision,
            source="board",
            span="p2",
            request_id=key,
            valid_from=at,
        )

    renewed = review("first")
    assert review("first") == renewed
    a.sync("alpha")
    assert a.ask(ALICE, Q, valid_at=FEB).value == "Alex"
    assert a.ask(ALICE, Q, valid_at=end).status == "unsupported"
    with pytest.raises(PermissionError):
        review("other")
    with pytest.raises(PermissionError):
        review("past-end", end)


def test_unauthorized_replacements_do_not_disclose_revisions() -> None:
    a = fresh()
    remember(a, source="board")
    a.access = lambda _: replace(GRANT, sources=frozenset({"charter", "directory"}))
    for revision in (1, 99):
        with pytest.raises(PermissionError, match="Replacement unavailable"):
            remember(a, "Jane", replaces=(revision,))


def test_replayed_correction_after_archive_does_not_recreate_it() -> None:
    a = fresh()
    remember(a)
    second = remember(a, "Jane", replaces=(1,))
    a.archive(ADMIN, "CEO_OF", "target", "Acme", request_id="forget")
    assert remember(a, "Jane", replaces=(1,)) == second
    a.sync("alpha")
    assert a.ask(ALICE, Q).status == "unsupported"


def test_version_bumps_match_definition_changes() -> None:
    a = fresh()
    with pytest.raises(ValueError, match="major"):
        publish(a, vocabulary("1.1.0", "Acting head"))
    v = vocabulary("1.0.1")
    v.relationships["CEO_OF"].aliases.append("head")
    with pytest.raises(ValueError, match="minor"):
        publish(a, v)


def test_invalid_focus_is_not_an_entity() -> None:
    a = fresh()
    a.note(ALICE, "A" * 300)
    assert a.ask(ALICE, "Who leads @focus?").status == "unsupported"
    assert a.ask(ALICE, "Who leads bad\x00name?").status == "unsupported"


def test_slot_graph_rechecks_the_current_receipt_after_edits() -> None:
    from seocho.memory.agent import IndexedMemoryGraph

    a = OntologyAgent(InMemoryJournal(), IndexedMemoryGraph(), access)
    publish(a, vocabulary())
    first = remember(a)
    a.sync("alpha")
    result = a.ask(BOB, Q)
    assert result.value == "Alex" and result.receipt
    ref = result.receipt.answer_id
    remember(a, "Jo", replaces=(first.revision,))
    assert a.ask(BOB, Q).status == "stale"
    a.sync("alpha")
    assert a.ask(BOB, Q, reference=ref).status == "unsupported"
    assert a.ask(BOB, Q, known_at=first.sequence, reference=ref).value == "Alex"
    assert a.ask(BOB, Q).value == "Jo"
    a.archive(ADMIN, "CEO_OF", "target", "Acme", request_id="forget")
    a.sync("alpha")
    assert a.ask(BOB, Q, known_at=first.sequence, reference=ref).status == "unsupported"


def test_slot_graph_keeps_the_archive_boundary_and_isolates_keys() -> None:
    from seocho.memory.agent import IndexedMemoryGraph

    graph = IndexedMemoryGraph()
    oracle = InMemoryGraph()
    base = dict(
        kind="fact",
        src="A",
        dst="B",
        entity="one",
        value="two",
        anchor="source",
        relation="LINK",
        meaning="v1",
    )
    other = dict(base, anchor="target")
    archive = {"kind": "archive"}
    coords = [("a", "x"), ("b", "x"), ("a", "y")]
    for index, seq, data in [
        (1, 1, base),
        (2, 2, other),
        (0, 9, base),
        (0, 9, other),
        (0, 3, base),
        (0, 5, other),
        (0, 5, archive),
        (0, 8, archive),
        (0, 8, archive),
        (0, 1, other),
        (0, 10, archive),
        (0, 11, base),
        (1, 1, archive),
        (1, 2, archive),
        (1, 2, archive),
        (2, 3, archive),
        (0, 12, archive),
    ]:
        for g in (oracle, graph):
            g.apply(*coords[index], seq, data)
        if index == 0 and seq == 8:
            assert not isinstance(graph._slots[coords[0]], dict)
        for ws, key in coords:
            for version in (1, 2, 3, 5, 9, 11):
                for probe in (
                    base,
                    other,
                    dict(base, meaning="v2"),
                    dict(base, relation="OTHER"),
                    dict(base, value="wrong"),
                ):
                    assert graph.read(ws, key, version, probe) == oracle.read(
                        ws, key, version, probe
                    )
    assert not graph._slots


def test_slot_graph_cannot_replay_an_already_synced_memory_journal() -> None:
    from seocho.memory.agent import IndexedMemoryGraph

    agent = fresh()
    remember(agent)
    agent.sync("alpha")
    assert agent.ask(BOB, Q).status == "supported"
    replacement = OntologyAgent(agent.journal, IndexedMemoryGraph(), access)
    assert replacement.sync("alpha") == 0
    assert replacement.ask(BOB, Q).status != "supported"
