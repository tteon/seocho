"""Opt-in approval checks for actions justified by an ontology answer.

All identifiers, including grant generations and versioned evidence IDs,
come from the trusted application. The caller owns publication of snapshots
and must check the latest one atomically with the first effect.
"""

from __future__ import annotations

from dataclasses import dataclass

from .types import Answer, Scope, text


@dataclass(frozen=True)
class EvidenceSnapshot:
    """The recipient's state for one scoped action. A missing value blocks use."""

    scope: Scope
    action: str
    resource_id: str
    grant_id: str
    value: str | None
    facts: frozenset[str]
    enabled: bool
    conflict: bool

    def __post_init__(self) -> None:
        if not isinstance(self.scope, Scope):
            raise TypeError("Expected a trusted Scope")
        for item in (self.action, self.resource_id, self.grant_id):
            text(item)
        if self.value is not None:
            text(self.value)
        if not isinstance(self.enabled, bool) or not isinstance(self.conflict, bool):
            raise TypeError("Expected explicit permission and conflict flags")
        _validate_facts(self.facts)


def _validate_facts(facts: frozenset[str]) -> None:
    if not isinstance(facts, frozenset):
        raise TypeError("Expected immutable evidence identifiers")
    for fact in facts:
        text(fact)


@dataclass(frozen=True)
class EvidenceApproval:
    """A host record, not an authorization token supplied by a model or caller.

    Each witness is a conjunction of versioned facts. One complete original
    witness must survive. Bind the returned record to a unique job in trusted
    storage. A new approval must have a new job identity.
    """

    answer: Answer
    approved: EvidenceSnapshot
    witnesses: tuple[frozenset[str], ...]

    def __post_init__(self) -> None:
        original = self.approved
        receipt = self.answer.receipt
        if (
            self.answer.status != "supported"
            or receipt is None
            or receipt.support_status != "supported"
            or receipt.workspace_id != original.scope.workspace_id
            or receipt.session_id != original.scope.session_id
            or not receipt.usage.memory_revision_refs
            or self.answer.value is None
            or self.answer.value != original.value
            or not original.enabled
            or original.conflict
        ):
            raise ValueError(
                "Approval requires a supported, scoped answer and an active grant"
            )
        if not isinstance(self.witnesses, tuple) or not self.witnesses:
            raise ValueError("Expected at least one original witness")
        for path in self.witnesses:
            _validate_facts(path)
            if not path or not path <= original.facts:
                raise ValueError("Every witness must be complete at approval")

    def allows(self, current: EvidenceSnapshot) -> bool:
        """Check a trusted current snapshot. This cannot detect an unseen withdrawal."""
        original = self.approved
        return (
            current.scope == original.scope
            and current.action == original.action
            and current.resource_id == original.resource_id
            and current.grant_id == original.grant_id
            and current.enabled
            and not current.conflict
            and current.value == original.value
            and any(path <= current.facts for path in self.witnesses)
        )
