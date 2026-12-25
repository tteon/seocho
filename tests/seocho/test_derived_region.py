"""A shorter lookup must retain the approved meaning and complete evidence."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import pytest

from examples.agent_memory.derived_region import (
    AUTHOR,
    REVIEWER,
    Demo,
    propose,
    demonstrate,
)
from seocho.semantic_layer.role_sql import Clarify

BOOK = "book market for order 7"
SERVICE = "service market for order 7"


def test_approval_changes_role_and_invalidates_old_projection() -> None:
    with closing(Demo()) as demo:
        demo.refresh()
        pending = propose(demo.agent, corrected=True)
        before = demo.ask(AUTHOR, BOOK)
        assert before.role == "DELIVERY_REGION" and before.proof[-1] == 52
        assert len(before.path) == 2
        with pytest.raises(PermissionError):
            demo.agent.ontology.approve(AUTHOR, pending)
        demo.agent.ontology.approve(REVIEWER, pending)
        direct = demo.ask(AUTHOR, BOOK)
        assert direct.role == "BUYER_REGION" and direct.proof == (7, 11, 21, 31, 41, 51)
        assert len(direct.path) == direct.sql.count(" JOIN ") == 5
        demo.refresh()
        cached = demo.ask(AUTHOR, BOOK)
        assert len(cached.path) == cached.sql.count(" JOIN ") == 2
        assert cached.proof == direct.proof
        assert demo.ask(AUTHOR, SERVICE).proof == before.proof


@pytest.mark.parametrize("country,region", [(42, 52), (43, 51)])
def test_change_rechecks_the_witness_even_when_endpoint_is_unchanged(
    country: int, region: int
) -> None:
    with closing(Demo()) as demo:
        demo.refresh()
        # Under the old glossary, service market follows the buyer.
        old = demo.ask(AUTHOR, SERVICE)
        with demo.db:
            demo.db.execute("UPDATE cities SET country=? WHERE id=31", (country,))
        current = demo.ask(AUTHOR, SERVICE)
        assert len(current.path) == 5 and current.proof[-2:] == (country, region)
        assert current.proof != old.proof
        demo.refresh()
        assert demo.ask(AUTHOR, SERVICE).proof == current.proof


def test_incomplete_or_foreign_paths_never_use_a_previous_result() -> None:
    with closing(Demo()) as demo:
        demo.refresh()
        with pytest.raises(PermissionError):
            demo.ask(replace(AUTHOR, workspace_id="other"), BOOK)
        for question in ("market for order 7", "book market for order 07"):
            with pytest.raises(ValueError):
                demo.ask(AUTHOR, question)
        with demo.db:
            demo.db.execute("DELETE FROM cities WHERE id=32")
        with pytest.raises(Clarify):
            demo.refresh()
        with pytest.raises(Clarify):
            demo.ask(AUTHOR, BOOK)
        assert len(demo.ask(AUTHOR, SERVICE).path) == 5


def test_review_graph_contains_both_plans(tmp_path: Path) -> None:
    path = tmp_path / "review.html"
    demonstrate(path)
    body = path.read_text(encoding="utf-8")
    assert "BUYER_REGION_proof" in body and "5 joins" in body and "2 joins" in body
