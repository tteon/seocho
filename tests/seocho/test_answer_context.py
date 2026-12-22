"""Unit contracts for answer preferences and the presence of graph values."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest

from seocho.query.answer_context import has_record_content, normalize_query_context


@pytest.mark.parametrize(
    "context",
    [
        None,
        {},
        {"role": "\x00 \t\n" * 2_001},
        {"focus": [None, {}, (" ", [])], "constraints": {"notes": ["\t", None]}},
    ],
)
def test_blank_preferences_are_omitted_before_size_check(
    context: dict[str, object] | None,
) -> None:
    assert normalize_query_context(context) is None


def test_normalization_is_stable_without_mutating_input() -> None:
    focus = [" 지연 ", "\x00", "누락"]
    fields = MappingProxyType(
        {" role ": " 검\x00토자 ", "focus": focus, "extra": ("a", None)}
    )
    assert (
        normalize_query_context(fields)
        == '{"extra":["a"],"focus":["지연","누락"],"role":"검토자"}'
    )
    assert focus == [" 지연 ", "\x00", "누락"]


def test_normalized_json_limit_counts_all_fields_and_unicode_characters() -> None:
    context = {
        "focus": ["가" * (2_000 - len('{"focus":[""],"role":"a"}'))],
        "role": "a",
    }
    encoded = normalize_query_context(context)
    assert encoded is not None and len(encoded) == 2_000
    with pytest.raises(ValueError, match="query_context"):
        normalize_query_context({**context, "role": "ab"})


@pytest.mark.parametrize(
    "context",
    [
        "reader",
        [],
        {1: "value"},
        {" ": "value"},
        {"role\n": "reader"},
        {"extra": {"key\x7f": "text"}},
        {"role": "", " role ": "reader"},
        {"extra": {"key": "a", "key ": "b"}},
        {"focus": {"a", "b"}},
        {"focus": [object()]},
        {"task": 0},
        {"role": False},
    ],
)
def test_invalid_input_is_rejected(context: Any) -> None:
    with pytest.raises(ValueError, match="query_context"):
        normalize_query_context(context)


def test_depth_counts_containers_including_the_root() -> None:
    shared = {"a": [("value",)]}
    assert normalize_query_context({"a": shared, "b": shared}) == (
        '{"a":{"a":[["value"]]},"b":{"a":[["value"]]}}'
    )
    with pytest.raises(ValueError, match="query_context"):
        normalize_query_context({"extra": [shared]})


def test_cyclic_preferences_are_rejected() -> None:
    cyclic: dict[str, object] = {}
    cyclic["focus"] = [cyclic]
    with pytest.raises(ValueError, match="query_context"):
        normalize_query_context(cyclic)


def test_empty_record_values_do_not_count_as_evidence() -> None:
    assert not has_record_content([])
    assert not has_record_content(
        [{}, {"value": None}, {"items": [" \n", (None,), {}, []]}]
    )


@pytest.mark.parametrize("value", [0, 0.0, False, "North"])
def test_populated_record_values_count_as_evidence(value: object) -> None:
    assert has_record_content([{"value": None}, {"items": [{"nested": value}]}])
