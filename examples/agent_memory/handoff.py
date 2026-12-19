"""Hand a receipt to a second agent and recheck it before releasing a name."""

from collections.abc import Callable
from dataclasses import replace

from examples.agent_memory.ontology_demo import (
    ADMIN,
    ALICE,
    BOB,
    JAN,
    Q,
    ROUTES,
    vocabulary,
)
from seocho.memory.agent import (
    Access,
    Answer,
    InMemoryGraph,
    InMemoryJournal,
    OntologyAgent,
    Scope,
)


recipient = replace(BOB, agent_id="verifier", session_id="two")


def relay(
    reader: OntologyAgent,
    scope: Scope,
    question: str,
    reference: str | None,
    model: Callable[[str], str],
    permit: Callable[[Scope, tuple[str, ...]], bool],
) -> Answer | None:
    """Return a checked answer and its receipt to the host, or withhold both."""
    # An absent reference would turn ask() into a new, unpinned query.
    if not isinstance(reference, str) or not reference.strip():
        return None
    before = reader.ask(scope, question, reference=reference)
    if before.status != "supported" or before.value is None or not before.receipt:
        return None
    if not permit(scope, before.receipt.usage.provenance_refs):
        return None
    candidate = model(before.value)
    # Even a correction with identical text can invalidate this receipt.
    after = reader.ask(scope, question, reference=reference)
    if after.status != "supported" or after.value != before.value or not after.receipt:
        return None
    return after if candidate == after.value else None


def allow_local_echo(scope: Scope, sources: tuple[str, ...]) -> bool:
    """Demo policy for the local echo callback only."""
    return scope == recipient and set(sources) == {"charter", "directory"}


def example() -> tuple[OntologyAgent, OntologyAgent, str]:
    journal, graph = InMemoryJournal(), InMemoryGraph()

    def access(scope: Scope) -> Access:
        if scope not in (ALICE, ADMIN, recipient):
            return Access("policy-1", frozenset())
        return Access(
            "policy-1",
            frozenset({"charter", "directory"}),
            propose=scope == ALICE,
            write=scope == ALICE,
            review=scope == ADMIN,
        )

    writer = OntologyAgent(journal, graph, access)
    reader = OntologyAgent(journal, graph, access)
    token = writer.ontology.propose(
        ALICE, vocabulary(), ROUTES, source="charter", span="section 1", valid_from=JAN
    )
    writer.ontology.approve(ADMIN, token)
    writer.remember(
        ALICE,
        "CEO_OF",
        "target",
        "Acme",
        "Alex",
        source="directory",
        span="row 1",
        request_id="first",
        valid_from=JAN,
    )
    writer.sync(ALICE.workspace_id)
    result = writer.ask(ALICE, Q)
    if not result.receipt:
        raise RuntimeError("Missing producer receipt")
    return writer, reader, result.receipt.answer_id


if __name__ == "__main__":
    _, reader, receipt = example()
    answer = relay(reader, recipient, Q, receipt, lambda name: name, allow_local_echo)
    print(answer.value if answer else "withheld")
