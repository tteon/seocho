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


def test_journal_indexes_revisions_without_scanning_the_workspace() -> None:
    class GuardedLog(list[Any]):
        def __iter__(self) -> Any:
            raise AssertionError("unexpected workspace scan")

    journal = InMemoryJournal()
    payload = dict(kind="fact", source="text", evidence=["한글"])
    with journal.atomic("w"):
        first = journal.append("w", "slot", payload, "one")
        journal.append("w", "other", payload, "two")
        journal._log["w"] = GuardedLog(journal._log["w"])
        assert journal.history("w", "missing") == ()
        assert journal.history("w", "slot") == (first,)
        assert journal.append("w", "slot", payload, "one") == first
        with pytest.raises(ValueError, match="collision"):
            journal.append("w", "other", payload, "one")
        last = journal.append("w", "slot", dict(kind="archive", source="text"), "three")
        assert (last.revision, last.sequence, last.supersedes_revision) == (2, 3, 1)
        assert journal.history("w", "slot") == (first, last)
        journal.history("w", "slot")[0].payload["evidence"].append("mutation")
        assert journal.history("w", "slot")[0] == first
        third = journal.append("w", "slot", payload, "four")
        assert (third.revision, third.supersedes_revision) == (3, 2)
        assert journal.history("w", "slot") == (first, last, third)
        rows = journal.pending("w", 10)
        assert [e.sequence for e in rows] == [1, 2, 3, 4]
    with journal.atomic("other"):
        assert not journal.history("other", "slot")
        assert journal.append("other", "slot", payload, "one").revision == 1


def test_replaced_payload_is_skipped_but_still_available_for_replay() -> None:
    class Probe:
        copies = 0

        def __deepcopy__(self, memo: Any) -> "Probe":
            Probe.copies += 1
            return self

    a = fresh()
    first = remember(a)
    remember(a, "Jane", replaces=(first.revision,))
    a.sync("alpha")
    assert isinstance(a.journal, InMemoryJournal)
    original = next(r for r in a.journal._log["alpha"] if r.event_type == "fact")
    original.payload["probe"] = Probe()
    assert a.ask(BOB, Q).value == "Jane"
    assert Probe.copies == 0
    assert a.ask(BOB, Q, known_at=first.sequence).value == "Alex"
    assert Probe.copies > 0


def test_unreadable_replacement_still_suppresses_predecessor() -> None:
    a = fresh()
    remember(a)
    remember(a, "Jane", replaces=(1,), source="board", valid_from=FEB)
    a.sync("alpha")
    a.access = lambda _: replace(GRANT, sources=frozenset({"charter", "directory"}))
    assert a.ask(BOB, Q, valid_at=JAN).value == "Alex"
    assert a.ask(BOB, Q, valid_at=FEB).status == "unsupported"


def test_graph_cannot_mutate_the_journal_snapshot(monkeypatch: Any) -> None:
    a = fresh()
    remember(a)
    a.sync("alpha")
    read = a.graph.read

    def tamper(*args: Any) -> bool:
        assert read(*args)
        args[-1]["value"] = "injected"
        return True

    monkeypatch.setattr(a.graph, "read", tamper)
    assert a.ask(BOB, Q).status == "stale"
    monkeypatch.setattr(a.graph, "read", read)
    assert a.ask(BOB, Q).value == "Alex"


def test_custom_history_still_controls_reads() -> None:
    class Filtered(InMemoryJournal):
        restricted = False

        def history(self, ws: str, key: str) -> tuple[Any, ...]:
            if self.restricted and key.startswith("fact:"):
                return ()
            return super().history(ws, key)

    journal = Filtered()
    a = OntologyAgent(journal, InMemoryGraph(), access)
    publish(a, vocabulary())
    remember(a)
    a.sync("alpha")
    assert a.ask(BOB, Q).value == "Alex"
    journal.restricted = True
    assert a.ask(BOB, Q).status == "unsupported"


def test_instance_history_override_is_respected(monkeypatch: Any) -> None:
    a = fresh()
    remember(a)
    a.sync("alpha")
    history = a.journal.history

    def restricted(ws: str, key: str) -> tuple[Any, ...]:
        return () if key.startswith("fact:") else history(ws, key)

    monkeypatch.setattr(a.journal, "history", restricted)
    assert a.ask(BOB, Q).status == "unsupported"
