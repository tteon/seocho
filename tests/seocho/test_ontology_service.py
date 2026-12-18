"""Contract checks for the opt-in SDK, transfer and service host."""

from dataclasses import asdict, replace
import json
from pathlib import Path
from typing import Any

import pytest

from seocho import Seocho
from seocho.memory.agent import (
    Access,
    EvidenceQuery,
    FactInput,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
)
from examples.agent_memory.ontology_demo import (
    ADMIN,
    ALICE,
    BOB,
    JAN,
    FEB,
    Q,
    ROUTES,
    access,
    vocabulary,
)

FACT = FactInput("CEO_OF", "target", "Acme", "directory", "row 1", "first", JAN)


def agent() -> OntologyAgent:
    a = OntologyAgent(InMemoryJournal(), InMemoryGraph(), access)
    draft = a.ontology.propose(
        ALICE, vocabulary(), ROUTES, source="charter", span="section", valid_from=JAN
    )
    a.ontology.approve(ADMIN, draft)
    return a


def local(a: OntologyAgent, s: Scope) -> Seocho:
    return Seocho(
        ontology_agent=a,
        workspace_id=s.workspace_id,
        user_id=s.subject,
        agent_id=s.agent_id,
        session_id=s.session_id,
    )


def test_sdk_fresh_read_reissue_and_correction() -> None:
    a = agent()
    writer = local(a, ALICE)
    reader = local(a, BOB)
    first = writer.add("Alex", fact=FACT)
    assert first.metadata == writer.add("Alex", fact=FACT).metadata
    assert reader.ask(Q, evidence=EvidenceQuery()) == ""
    a.sync("alpha")
    res = reader.ask_response(Q, evidence=EvidenceQuery())
    assert res.response == "Alex"
    ref = res.answer_envelope["evidence_bundle"]["answer_id"]
    assert writer.ask(Q, evidence=EvidenceQuery(reference=ref)) == "Alex"
    writer.add(
        "Alex",
        fact=replace(
            FACT, span="row 2", request_id="second", valid_from=FEB, replaces=(1,)
        ),
    )
    a.sync("alpha")
    assert not reader.ask(Q, evidence=EvidenceQuery(reference=ref))
    writer.add(
        "Jane",
        fact=replace(
            FACT, span="row 3", request_id="third", valid_from=FEB, replaces=(2,)
        ),
    )
    pending = reader.ask_response(Q, evidence=EvidenceQuery())
    assert (
        not pending.response
        and pending.answer_envelope["support_assessment"]["status"] == "stale"
    )
    a.sync("alpha")
    earlier = EvidenceQuery(reference=ref, known_at=first.metadata["sequence"])
    assert reader.ask(Q, evidence=earlier) == "Alex"
    assert reader.ask(Q, evidence=EvidenceQuery()) == "Jane"
    a.access = lambda _: Access("p2", frozenset({"charter"}))
    assert reader.ask(Q, evidence=earlier) == ""


def test_sdk_no_fallback_or_scope_overrides() -> None:
    a = agent()
    w = local(a, ALICE)
    with pytest.raises(ValueError):
        Seocho(ontology_agent=a)
    with pytest.raises(ValueError):
        w.add("Alex")
    with pytest.raises(ValueError):
        w.ask(Q)
    with pytest.raises(ValueError):
        w.add("Alex", fact=FACT, agent_id="someone")
    with pytest.raises(ValueError):
        w.ask(Q, evidence=EvidenceQuery(), database="elsewhere")
    w.user_id = "admin"
    with pytest.raises(ValueError):
        w.ask(Q, evidence=EvidenceQuery())


def test_idempotency_isolated_by_signed_session() -> None:
    a = agent()
    local(a, ALICE).add("Alex", fact=FACT)
    local(a, replace(ALICE, session_id="other")).add("Jane", fact=FACT)
    a.sync("alpha")
    assert a.ask(BOB, Q).status == "conflict"


def test_move_is_explicit_and_preserves_expiry(monkeypatch: pytest.MonkeyPatch) -> None:
    import seocho.memory.agent.working as working

    clock = 0
    monkeypatch.setattr(working, "monotonic", lambda: clock)
    a = agent()
    target = replace(ALICE, session_id="new")
    with pytest.raises(PermissionError):
        a.note(ALICE, "private")
    a.access = lambda s: replace(access(s), notes=True)
    a.note(ALICE, "private")
    with pytest.raises(PermissionError):
        a.resume(target, "one")
    a.access = lambda s: replace(access(s), notes=True, resume_from=frozenset({"one"}))
    assert not a.resume(replace(target, subject="bob"), "one")
    a.note(target, "occupied")
    assert not a.resume(target, "one")
    a.note(target, "")
    clock = 1799
    assert a.resume(target, "one")
    assert not a.context(ALICE).note and a.context(target).note == "private"
    clock = 1801
    assert not a.context(target).note


def test_no_resume_after_source_or_policy_change() -> None:
    a = agent()
    target = replace(ALICE, session_id="new")
    base = replace(access(ALICE), notes=True, resume_from=frozenset({"one"}))
    for update in (dict(version="v2"), dict(sources=frozenset()), dict(notes=False)):
        changed = replace(base, **update)
        a.access = lambda s: changed if s == target else base
        a.note(ALICE, "Acme")
        with pytest.raises(PermissionError):
            a.resume(target, "one")


def test_notes_stay_bound_to_original_sources_even_if_grant_version_reused() -> None:
    a = agent()
    grant = replace(access(ALICE), notes=True, resume_from=frozenset({"one"}))
    a.access = lambda _: grant
    a.note(ALICE, "limited")
    a.access = lambda _: replace(grant, sources=frozenset())
    assert not a.context(ALICE).note
    assert not a.resume(replace(ALICE, session_id="new"), "one")


def test_http_signed_scope_and_policy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient
    from runtime.identity import issue_token, PrincipalMiddleware
    from runtime.ontology_agent_api import build_ontology_agent_router
    from runtime.ontology_agent_server import FilePolicy

    secret = "test" * 10
    monkeypatch.setenv("SEOCHO_AUTH_MODE", "token")
    monkeypatch.setenv("SEOCHO_AUTH_SECRET", secret)
    path = tmp_path / "policy"
    grant = dict(
        **asdict(ALICE),
        version="v1",
        notes=True,
        write=True,
        sources=["charter", "directory"],
    )
    path.write_text(json.dumps([grant]))
    policy = FilePolicy(path)
    a = agent()
    a.access = policy
    app = fastapi.FastAPI()
    app.add_middleware(PrincipalMiddleware)
    app.include_router(build_ontology_agent_router(a, policy.resolve))
    url = "/api/ontology-agent"

    def headers(**kw: Any) -> dict[str, str]:
        token = issue_token(secret, role="user", **kw)
        return {"Authorization": "Bearer " + token}

    with TestClient(app) as c:
        for args in (
            dict(subject="alice", workspace_id="alpha"),
            asdict(BOB),
            dict(asdict(ALICE), session_id="two"),
        ):
            assert c.get(url + "/context", headers=headers(**args)).status_code == 403
        c.headers.update(headers(**asdict(ALICE)))
        assert c.get(url + "/context?workspace_id=other").status_code == 403
        assert (
            c.post(
                url + "/note", json=dict(value="memo", agent_id="forged")
            ).status_code
            == 422
        )
        assert c.post(url + "/note", json=dict(value="memo")).status_code == 200
        assert (
            c.post(url + "/ask", json=dict(question=Q, known_at=True)).status_code
            == 422
        )
        sdk = Seocho.remote("http://testserver", workspace_id="alpha", session=c)
        sdk.add("Alex", fact=FACT)
        a.sync("alpha")
        assert sdk.ask(Q, evidence=EvidenceQuery()) == "Alex"
        for invalid in ([grant, grant], [dict(grant, notes="false")], []):
            path.write_text(json.dumps(invalid))
            assert c.get(url + "/context").status_code == 403
        path.unlink()
        assert c.get(url + "/context").status_code == 403


def test_projector_retries_without_ack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("fastapi")
    from runtime.ontology_agent_server import FilePolicy, project_once

    a = agent()
    local(a, ALICE).add("Alex", fact=FACT)
    path = tmp_path / "policy"
    path.write_text(json.dumps([dict(**asdict(ALICE), version="p1", sources=[])]))
    policy = FilePolicy(path)
    apply = a.graph.apply

    def fail(*args: Any) -> None:
        raise RuntimeError("private failure")

    monkeypatch.setattr(a.graph, "apply", fail)
    project_once(a, policy)
    assert a.ask(BOB, Q).status == "stale"
    monkeypatch.setattr(a.graph, "apply", apply)
    project_once(a, policy)
    assert a.ask(BOB, Q).value == "Alex"
    assert a.sync("alpha") == 0
