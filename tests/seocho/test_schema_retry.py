from typing import Any

import pytest

from seocho.semantic_layer.role_sql import Clarify
from seocho.semantic_layer.schema_retry import Retry, schema_retry

NAMES = ("orders", "country", "calendar", "tax", "buyers", "sellers")
LINKS = (("buyers", "orders"), ("country", "buyers"), ("sellers", "orders"))


def choose(**options: Any) -> Retry:
    defaults = dict(
        shown=2,
        hits=3,
        extra=2,
        links=LINKS,
        failure="missing_column",
        retries_used=0,
        remaining_tokens=40,
        count_prompt=lambda names: len(names) * 10,
    )
    return schema_retry(NAMES, **(defaults | options))


def test_only_promote_visible_supported_neighbors() -> None:
    expected = Retry("graph", ("orders", "country", "buyers", "calendar"), 40)
    assert choose() == expected
    assert choose(links=tuple(reversed(LINKS))) == expected
    assert choose(hits=6).tables == ("orders", "country", "buyers", "sellers")
    assert choose(hits=6, links=LINKS + (("country", "sellers"),)).tables[-2:] == (
        "buyers",
        "sellers",
    )
    assert choose(policy="lexical") == Retry("lexical", NAMES[:4], 40)
    assert choose(failure="missing_table").route == "lexical"
    assert choose(failure="missing_table", policy="graph") == expected
    assert choose(links=()).route == "lexical"
    assert (
        choose(links=(("buyers", "orders"),) * 3 + (("country", "country"),)).route
        == "lexical"
    )
    assert (
        choose(links=(("orders", "sellers"), ("orders", "buyers")), hits=6).route
        == "lexical"
    )
    assert (
        choose(
            links=(("orders", "buyers"), ("buyers", "orders"), ("country", "calendar"))
        ).route
        == "lexical"
    )
    assert choose(shown=5) == Retry("stop")  # full next prompt exceeds budget
    assert choose(shown=5, remaining_tokens=60).tables == NAMES


@pytest.mark.parametrize(
    "options",
    [
        {"failure": "ok"},
        {"failure": "denied"},
        {"failure": "syntax"},
        {"failure": "missing_column: private detail"},
        {"retries_used": 1},
        {"retries_used": False},
        {"remaining_tokens": 0},
        {"shown": 6},
    ],
)
def test_stop_before_counting(options: dict[str, Any]) -> None:
    assert choose(
        count_prompt=lambda _: pytest.fail("unexpected retry"), **options
    ) == Retry("stop")


def test_budget_and_untrusted_inputs() -> None:
    assert choose(remaining_tokens=39) == Retry("stop")
    for bad in [False, 0, -1, 1.2]:
        with pytest.raises(Clarify):
            choose(count_prompt=lambda _: bad)
    with pytest.raises(Clarify, match="outside"):
        choose(links=(("orders", "other_workspace"),))
    for bad in [dict(extra=7), dict(hits=-1), dict(policy="typo"), dict(shown=True)]:
        with pytest.raises(Clarify):
            choose(**bad)
    with pytest.raises(Clarify):
        schema_retry(
            ("dup", "dup"),
            shown=1,
            hits=1,
            failure="missing_table",
            retries_used=0,
            extra=1,
            remaining_tokens=40,
            count_prompt=len,
        )
