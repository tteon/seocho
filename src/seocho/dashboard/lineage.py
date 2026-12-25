"""Portable review of one authorized execution. Never run queries in the viewer."""

from __future__ import annotations

import hashlib
import json
from importlib.resources import files
from pathlib import Path
from typing import Any, TYPE_CHECKING
from collections.abc import Iterable, Mapping

if TYPE_CHECKING:
    from ..agent.exchange import AgentExchange
    from ..memory.agent import Answer


def _ref(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:16]


class ReviewGraph:
    """One host-authorized graph. Labels and displayed plans must be safe to export."""

    def __init__(self, workspace_id: str, run_id: str) -> None:
        if not workspace_id.strip() or not run_id.strip():
            raise ValueError("workspace and run required")
        self.workspace_id = workspace_id
        self.run_id = run_id
        self._nodes: dict[str, dict[str, Any]] = {}
        self._edges: list[tuple[str, str, str]] = []

    def node(self, key: str, kind: str, label: str, detail: str = "") -> None:
        if not key or key in self._nodes or len(self._nodes) >= 150:
            raise ValueError("missing, duplicate or excess node")
        self._nodes[key] = dict(key=key, kind=kind, label=label, detail=detail)

    def link(self, source: str, target: str, relation: str) -> None:
        if (
            source not in self._nodes
            or target not in self._nodes
            or len(self._edges) >= 400
        ):
            raise ValueError("unknown endpoint or excess link")
        self._edges.append((source, target, relation))

    def exchange(self, event: AgentExchange) -> None:
        if event.workspace_id != self.workspace_id or event.run_id != self.run_id:
            raise ValueError("foreign exchange")
        for name in (event.sender_agent_id, event.recipient_agent_id):
            key = "agent:" + name
            if key not in self._nodes:
                self.node(key, "agent", name)
        self.link(
            "agent:" + event.sender_agent_id,
            "agent:" + event.recipient_agent_id,
            event.message_type,
        )

    def memory(self, key: str, answer: Answer) -> None:
        """Add only opaque references returned by the authorized memory lookup."""
        receipt = answer.receipt
        if receipt and receipt.workspace_id != self.workspace_id:
            raise ValueError("foreign memory")
        self.node(
            key, "memory", answer.status, receipt.ontology_version if receipt else ""
        )
        if receipt:
            for kind, refs in (
                ("revision", receipt.usage.memory_revision_refs),
                ("source", receipt.usage.provenance_refs),
            ):
                for ref in refs:
                    name = kind + ":" + _ref(ref)
                    if name not in self._nodes:
                        self.node(name, kind, _ref(ref))
                    self.link(name, key, "supports")

    def query(
        self,
        key: str,
        language: str,
        plans: Mapping[str, str],
        selected: str,
        *,
        pin: str,
    ) -> None:
        """Register display-only alternatives for an explicit host selection."""
        if (
            language not in ("SQL", "Cypher")
            or selected not in plans
            or not pin
            or not 1 <= len(plans) <= 8
        ):
            raise ValueError("expected pinned SQL or Cypher candidates")
        if any(
            not isinstance(k, str)
            or not k.strip()
            or not isinstance(v, str)
            or not v.strip()
            for k, v in plans.items()
        ):
            raise ValueError("expected named, nonempty plan previews")
        self.node(key, "query", language, plans[selected])
        self._nodes[key].update(plans=dict(plans), selected=selected, pin=pin)

    def context(
        self,
        key: str,
        *,
        direction: str = "upstream",
        hops: int = 2,
        relations: Iterable[str] | None = None,
    ) -> list[str]:
        """Select an ordered neighborhood on demand, without querying the store."""
        if (
            key not in self._nodes
            or direction not in ("upstream", "downstream")
            or not 0 <= hops <= 12
        ):
            raise ValueError("invalid graph selection")
        allowed = None if relations is None else set(relations)
        seen = {key}
        result = [key]
        frontier = {key}
        for _ in range(hops):
            following = set()
            for a, b, relation in self._edges:
                source, target = (a, b) if direction == "downstream" else (b, a)
                if (
                    source in frontier
                    and target not in seen
                    and (allowed is None or relation in allowed)
                ):
                    seen.add(target)
                    following.add(target)
                    result.append(target)
            if not following:
                break
            frontier = following
        return result

    def snapshot(self) -> dict[str, Any]:
        if not self._nodes:
            raise ValueError("no matching nodes")
        data = dict(
            workspace=_ref(self.workspace_id),
            run=_ref(self.run_id),
            nodes=list(self._nodes.values()),
            edges=self._edges,
        )
        body = json.dumps(data, sort_keys=True, ensure_ascii=True)
        return dict(
            json.loads(body), snapshot=hashlib.sha256(body.encode()).hexdigest()
        )

    def review(self, draft: Mapping[str, Any]) -> tuple[str, str, str]:
        """Resolve a proposal against the host snapshot. Never grant or execute."""
        if not isinstance(draft, Mapping):
            raise ValueError("expected a proposal object")
        note = draft.get("note", "")
        if not isinstance(note, str) or len(note) > 600:
            raise ValueError("invalid review note")
        if draft.get("snapshot") != self.snapshot()["snapshot"]:
            raise ValueError("stale or foreign proposal")
        key = draft.get("node")
        choice = draft.get("choice")
        if (
            not isinstance(key, str)
            or not isinstance(choice, str)
            or choice not in self._nodes.get(key, {}).get("plans", {})
        ):
            raise ValueError("unknown candidate")
        return key, choice, note

    def write(self, path: Path) -> None:
        """Create a new private HTML file, refusing to overwrite existing paths."""
        payload = json.dumps(self.snapshot(), ensure_ascii=True).replace("<", "\\u003c")
        template = (
            files("seocho.dashboard")
            .joinpath("lineage.html")
            .read_text(encoding="utf-8")
        )
        import os

        with open(
            path, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)
        ) as out:
            out.write(template.replace("__GRAPH__", json.dumps(payload)))


def from_spans(
    records: Iterable[Mapping[str, Any]], workspace_id: str, trace_id: str
) -> ReviewGraph:
    """Read explicitly scoped JSONL spans. Parentage never implies a memory read."""
    g = ReviewGraph(workspace_id, trace_id)
    parents = []
    seen: dict[str, Mapping[str, Any]] = {}
    for record in records:
        meta = record.get("metadata") or {}
        if not isinstance(meta, dict) or meta.get("trace_id") != trace_id:
            continue
        ws = meta.get("workspace_id")
        hashed = meta.get("seocho.workspace_hash")
        if ws is None and hashed is None:
            continue
        if (ws is not None and ws != workspace_id) or (
            hashed is not None and hashed != _ref(workspace_id)
        ):
            continue
        span = meta.get("span_id")
        if not isinstance(span, str) or not span:
            continue
        if span in seen:
            if seen[span] != record:
                raise ValueError("conflicting span ID")
            continue
        seen[span] = record
        if record.get("name") == "agent.exchange":
            sender, recipient = (
                meta.get("seocho.agent.sender"),
                meta.get("seocho.agent.recipient"),
            )
            if (
                isinstance(sender, str)
                and isinstance(recipient, str)
                and sender
                and recipient
            ):
                for name in (sender, recipient):
                    if "agent:" + name not in g._nodes:
                        g.node("agent:" + name, "agent", name)
                g.node(
                    "span:" + span,
                    "exchange",
                    str(meta.get("seocho.agent.message_type", "exchange")),
                )
                g.link("agent:" + sender, "span:" + span, "sends")
                g.link("span:" + span, "agent:" + recipient, "receives")
            else:
                g.node("span:" + span, "span", "agent.exchange")
        else:
            g.node("span:" + span, "span", str(record.get("name", "span")))
        parents.append(
            ("span:" + str(meta.get("parent_span_id") or ""), "span:" + span)
        )
    for parent, child in parents:
        if parent in g._nodes:
            g.link(parent, child, "parent")
    return g
