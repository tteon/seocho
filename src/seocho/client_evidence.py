"""Adapter for explicit, scoped ontology operations on the standard facade."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from typing import Any

from .memory.agent import EvidenceQuery, FactInput, Scope
from .memory.agent.service import slot
from .memory.agent.types import stamp
from .models import AskResponse, Memory
from .runtime_contract import RuntimePath


def _invoke(client: Any, action: str, **fields: Any) -> dict[str, Any]:
    agent = client._ontology_agent
    if agent is not None:
        scope = Scope(
            client.workspace_id, client.user_id, client.agent_id, client.session_id
        )
        if scope != client._ontology_scope:
            raise ValueError("Cannot change local ontology identity")
        fn = agent.remember if action == "remember" else agent.ask
        return asdict(fn(scope, **fields))
    if client._local_mode:
        raise ValueError("A local ontology_agent is required")
    return client._request_json(
        "POST",
        f"{RuntimePath.ONTOLOGY_AGENT}/{action}",
        params={"workspace_id": client.workspace_id},
        json_body={
            k: stamp(v) if isinstance(v, datetime) else v for k, v in fields.items()
        },
    )


def add_fact(client: Any, value: str, fact: FactInput) -> Memory:
    if not isinstance(fact, FactInput):
        raise TypeError("Expected FactInput")
    result = _invoke(client, "remember", value=value, **asdict(fact))
    return Memory(
        memory_id=slot(fact.relation, fact.anchor, fact.entity),
        workspace_id=client.workspace_id,
        content=value,
        source_type="ontology_fact",
        metadata={"revision": result["revision"], "sequence": result["sequence"]},
        status="committed",
    )


def ask_evidence(client: Any, message: str, evidence: EvidenceQuery) -> AskResponse:
    if not isinstance(evidence, EvidenceQuery):
        raise TypeError("Expected EvidenceQuery")
    result = _invoke(client, "ask", question=message, **asdict(evidence))
    status, receipt = result["status"], result.get("receipt")
    supported = status == "supported"
    if supported and (
        not isinstance(receipt, dict)
        or receipt.get("workspace_id") != client.workspace_id
        or not receipt.get("answer_id")
        or not isinstance(result.get("value"), str)
    ):
        raise ValueError("Missing or mismatched ontology evidence")
    response = result["value"] if supported else ""
    return AskResponse(
        response=response,
        runtime_mode="semantic",
        answer_envelope={
            "schema_version": "answer_envelope.v1",
            "query_mode": "ontology_memory",
            "answer": response,
            "support_assessment": {"status": status},
            "evidence_bundle": receipt if supported else {},
        },
    )
