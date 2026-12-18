"""Offline example of one company, a corrected CEO and a lagging graph projection.

The application owns the answer policy and the fixture. SEOCHO supplies the
ontology validator, revision, freshness check and receipt contracts.
"""

from __future__ import annotations

from datetime import date, timedelta

from seocho.memory import (
    AnswerReceipt,
    CausalToken,
    ContextEnvelope,
    MemoryRevision,
    MemoryUsageReceipt,
)
from seocho.ontology import NodeDef, Ontology, P, RelDef

WORKSPACE = "company-demo"
SCHEMA = Ontology(
    "leadership",
    version="1.0.0",
    nodes={
        name: NodeDef(properties={"name": P(str, unique=True)})
        for name in ("Person", "Company")
    },
    relationships={"CEO_OF": RelDef(source="Person", target="Company")},
)


def revision(number: int, person: str, source: str) -> MemoryRevision:
    """An authorized source explicitly corrects the same fact in revision two."""
    day = date(2026, 1, 1) + timedelta(days=number - 1)
    timestamp = f"{day.isoformat()}T09:00:00Z"
    return MemoryRevision(
        workspace_id=WORKSPACE,
        memory_id="acme-ceo",
        revision=number,
        sequence=number,
        event_type="leadership",
        occurred_at=timestamp,
        ingested_at=timestamp,
        provenance_id=source,
        supersedes_revision=number - 1 if number > 1 else None,
        payload={
            "nodes": [
                {"id": "leader", "label": "Person", "properties": {"name": person}},
                {"id": "acme", "label": "Company", "properties": {"name": "Acme Corp"}},
            ],
            "relationships": [{"type": "CEO_OF", "source": "leader", "target": "acme"}],
        },
    )


def answer(head: MemoryRevision, *, projected: int) -> tuple[str, AnswerReceipt]:
    """Use the caller's authorized head and an independently observed watermark."""
    if head.workspace_id != WORKSPACE or head.memory_id != "acme-ceo":
        raise ValueError("wrong workspace or memory")
    if not head.canonical:
        raise ValueError("expected the current canonical revision")
    token = CausalToken.for_workspace(WORKSPACE, head.sequence)
    context = ContextEnvelope(
        workspace_id=WORKSPACE,
        session_id="demo",
        intent_id="who-leads-acme",
        required_causal_token=token,
        memory_sequence_start=1,
        memory_sequence_end=head.sequence,
        graph_targets=("leaders",),
        projection_watermarks={"leaders": projected},
        required_slots=("CEO_OF",),
        ontology_version=SCHEMA.version,
        policy_version="demo-v1",
        prompt_version="none",
    )
    status, name = "unsupported", "withheld"
    if context.stale_targets:
        status = "stale"
    elif not SCHEMA.validate_extraction(dict(head.payload), closed=True):
        # Require one unambiguous CEO for this particular company.
        nodes = {
            node["id"]: node["properties"]["name"] for node in head.payload["nodes"]
        }
        matches = [
            nodes[rel["source"]]
            for rel in head.payload["relationships"]
            if rel["type"] == "CEO_OF" and nodes[rel["target"]] == "Acme Corp"
        ]
        if len(matches) == 1 and matches[0]:
            status, name = "supported", matches[0]
    used = status == "supported"
    ref = f"{head.memory_id}:r{head.revision}"
    usage = MemoryUsageReceipt(
        workspace_id=WORKSPACE,
        answer_id=f"demo-{head.sequence}-{projected}",
        memory_revision_refs=(ref,) if used else (),
        evidence_refs=(ref + "#CEO_OF",) if used else (),
        provenance_refs=(head.provenance_id,) if used else (),
        causal_token=token,
        missing_slots=() if used else context.required_slots,
    )
    receipt = AnswerReceipt(
        workspace_id=WORKSPACE,
        answer_id=usage.answer_id,
        session_id=context.session_id,
        intent_id=context.intent_id,
        support_status=status,
        usage=usage,
        ontology_version=context.ontology_version,
        policy_version=context.policy_version,
        prompt_version=context.prompt_version,
        model="offline-rule",
    )
    return name, receipt


def main() -> None:
    first = revision(1, "Alex Kim", "directory.md")
    correction = revision(2, "Jane Park", "board-note.md")
    for head, projected in [(first, 1), (correction, 1), (correction, 2)]:
        name, receipt = answer(head, projected=projected)
        source = next(iter(receipt.usage.provenance_refs), "-")
        print(
            f"r{head.revision}  graph={projected}  {receipt.support_status:<11}  {name:<10}  {source}"
        )


if __name__ == "__main__":
    main()
