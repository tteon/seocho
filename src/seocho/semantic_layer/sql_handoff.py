"""Host-side, two-party approval of a semantic plan via OntologyAgent."""

from __future__ import annotations

import json
from collections.abc import MutableMapping
from dataclasses import asdict, dataclass, replace
from typing import Any
from uuid import uuid4

from seocho.memory.agent import Binding, OntologyAgent, Scope
from seocho.memory.agent.service import slot
from seocho.memory.agent.types import digest, now, text
from seocho.memory.contracts import AnswerReceipt

from .role_sql import Clarify
from .verified_sql import Change, Dataset, Output, Plan, compile_plan, revise, _validate

Edits = tuple[tuple[Change, ...], ...]

RELATION = "HAS_REPORT"
RULE = Binding(RELATION, "source", ("Report for {entity}?",))
DRAFT = "report-proposal"
REVIEW = "report-review"


@dataclass(frozen=True)
class Proposal:
    key: str
    author: Scope
    policy: str
    ontology: str
    plan: Plan
    output: Output
    binding: str
    sources: tuple[str, ...]
    evidence: str
    allowed_edits: Edits = ()

    def fingerprint(self) -> str:
        return str(digest("report-v1", asdict(self)))


@dataclass(frozen=True)
class Reviewed:
    proposal: Proposal
    reviewer: Scope
    revision: int
    evidence: str

    def to_json(self) -> str:
        """Encode only for the trusted host store. May contain sensitive filters."""
        return json.dumps(
            {"schema": "report-v1", "item": asdict(self)},
            sort_keys=True,
            allow_nan=False,
        )

    @classmethod
    def from_json(cls, payload: str) -> Reviewed:
        """Restore a private record. Handoff.read still verifies the live receipt."""
        try:
            raw = json.loads(payload)
            item = raw["item"]
            proposal = item["proposal"]
            plan = proposal["plan"]
            plan["fields"] = tuple(plan["fields"])
            plan["filters"] = tuple((k, v) for k, v in plan["filters"])
            proposal["plan"] = Plan(**plan)
            proposal["allowed_edits"] = tuple(
                tuple(Change(**c) for c in group) for group in proposal["allowed_edits"]
            )
            proposal["author"] = Scope(**proposal["author"])
            proposal["output"] = tuple((k, v) for k, v in proposal["output"])
            proposal["sources"] = tuple(proposal["sources"])
            item["reviewer"] = Scope(**item["reviewer"])
            item["proposal"] = Proposal(**proposal)
            result = cls(**item)
            if type(result.revision) is not int or result.to_json() != payload:
                raise ValueError
            return result
        except (KeyError, ValueError, TypeError) as exc:
            raise Clarify("invalid stored report") from exc


@dataclass(frozen=True)
class Handoff:
    """The host supplies authenticated scopes, private storage and an approved RULE.

    Publish the returned key only after review and graph sync. The store
    is host-owned. A caller can only request a key, never supply a receipt.
    """

    agent: OntologyAgent
    records: MutableMapping[str, Reviewed]

    def propose(
        self,
        scope: Scope,
        db: Any,
        data: Dataset,
        plan: Plan,
        expected: Output,
        *,
        evidence: str,
        allowed_edits: Edits = (),
    ) -> Proposal:
        if scope.workspace_id != data.workspace_id:
            raise PermissionError("workspace mismatch")
        grant = self.agent.access(scope)
        grant.require(DRAFT, data.dataset_id)
        bound = compile_plan(db, data, plan, expected)
        grant.require(*bound.sources)
        if len(allowed_edits) > 32:
            raise Clarify("too many edit alternatives")
        for group in allowed_edits:
            if not 1 <= len(group) <= 8:
                raise Clarify("invalid edit group")
            edited = revise(plan, group)
            for name, value in edited.filters:
                _validate(data.catalog.fields[name], value)
        vocab = self.agent.ontology.recall(scope)
        if not vocab or RULE not in vocab.routes:
            raise Clarify("report binding unavailable")
        key = uuid4().hex
        proposal = Proposal(
            key,
            scope,
            grant.version,
            vocab.identity,
            plan,
            expected,
            bound.binding,
            (data.dataset_id, *bound.sources),
            text(evidence),
            allowed_edits,
        )
        self.agent.remember(
            scope,
            RELATION,
            "source",
            key,
            proposal.fingerprint(),
            source=DRAFT,
            span=evidence,
            request_id="draft-" + key,
        )
        return proposal

    def _receipt(
        self, scope: Scope, key: str, source: str
    ) -> tuple[str, AnswerReceipt]:
        grant = self.agent.access(scope)
        grant.require(source)
        answer = self.agent.ask(scope, RULE.questions[0].format(entity=text(key)))
        receipt = answer.receipt
        if (
            not answer.value
            or not receipt
            or receipt.intent_id != RELATION
            or receipt.policy_version != grant.version
            or source not in receipt.usage.provenance_refs
            or not receipt.usage.memory_revision_refs
            or receipt.usage.memory_revision_refs[-1].rpartition(":")[0]
            != slot(RELATION, "source", key)
        ):
            raise Clarify("report unavailable or not current")
        return answer.value, receipt

    def approve(
        self,
        scope: Scope,
        db: Any,
        data: Dataset,
        draft: Proposal,
        checked: Plan,
        expected: Output,
        *,
        evidence: str,
        allowed_edits: Edits = (),
    ) -> str:
        """Reviewer supplies independently verified bindings and an evidence reference."""
        if (
            scope.workspace_id != data.workspace_id
            or draft.author.workspace_id != scope.workspace_id
            or draft.author.subject == scope.subject
            or draft.author.agent_id == scope.agent_id
            or not self.agent.access(scope).review
        ):
            raise PermissionError("independent reviewer required")
        self.agent.access(scope).require(*draft.sources, REVIEW)
        value, receipt = self._receipt(scope, draft.key, DRAFT)
        if (
            value != draft.fingerprint()
            or draft.policy != receipt.policy_version
            or draft.ontology != receipt.ontology_version
            # Compare the typed payload. Python equality conflates True and 1.
            or replace(draft, plan=checked, allowed_edits=allowed_edits).fingerprint()
            != value
            or draft.output != expected
        ):
            raise Clarify("review disagrees with proposal")
        bound = compile_plan(db, data, checked, expected)
        self.agent.access(scope).require(*bound.sources)
        if bound.binding != draft.binding:
            raise Clarify("stale bindings")
        try:
            revision = int(receipt.usage.memory_revision_refs[-1].rpartition(":")[2])
        except ValueError as exc:
            raise Clarify("unexpected proposal revision") from exc
        write = self.agent.revalidate(
            scope,
            RELATION,
            "source",
            draft.key,
            revision,
            source=REVIEW,
            span=text(evidence),
            request_id="review-" + draft.key,
            valid_from=now(),
        )
        self.records[draft.key] = Reviewed(draft, scope, write.revision, evidence)
        return draft.key

    def read(self, scope: Scope, key: str) -> tuple[Reviewed, AnswerReceipt]:
        value, receipt = self._receipt(scope, key, REVIEW)
        item = self.records.get(key)
        if (
            not item
            or item.proposal.key != key
            or item.proposal.author.workspace_id != scope.workspace_id
            or item.reviewer.workspace_id != scope.workspace_id
            or item.reviewer.subject == item.proposal.author.subject
            or item.reviewer.agent_id == item.proposal.author.agent_id
            or item.proposal.policy != receipt.policy_version
            or item.proposal.ontology != receipt.ontology_version
            or item.proposal.fingerprint() != value
            or not receipt.usage.memory_revision_refs[-1].endswith(f":{item.revision}")
            or item.evidence not in receipt.usage.evidence_refs
        ):
            raise Clarify("missing or stale report")
        self.agent.access(scope).require(*item.proposal.sources)
        return item, receipt

    def withdraw(self, scope: Scope, key: str) -> None:
        grant = self.agent.access(scope)
        grant.require(REVIEW)
        item = self.records.get(key)
        if (
            not item
            or item.reviewer.workspace_id != scope.workspace_id
            or not grant.review
        ):
            raise PermissionError("reviewer access required")
        self.agent.archive(
            scope, RELATION, "source", text(key), request_id="withdraw-" + key
        )
        self.records.pop(key, None)
