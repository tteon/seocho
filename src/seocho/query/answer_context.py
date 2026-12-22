"""Normalize optional answer preferences independently of query planning."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence, Set
from typing import Any

_CONTROLS = re.compile(r"[\x00-\x1f\x7f-\x9f]")
_MAX_DEPTH = 4
_MAX_CHARS = 2_000


def _clean(value: object, depth: int) -> object | None:
    if value is None:
        return None
    if isinstance(value, str):
        return _CONTROLS.sub("", value).strip() or None
    # Count containers, including the root. This also bounds cyclic input.
    if depth >= _MAX_DEPTH:
        raise ValueError(f"query_context allows at most {_MAX_DEPTH} nested containers")
    if isinstance(value, Mapping):
        fields: dict[str, object] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip() or _CONTROLS.search(key):
                raise ValueError(
                    "query_context keys must be nonblank strings without control characters"
                )
            name = key.strip()
            if name in fields:
                raise ValueError("query_context keys must be unique after trimming")
            fields[name] = _clean(item, depth + 1)
        return {key: item for key, item in fields.items() if item is not None} or None
    if isinstance(value, (list, tuple)):
        items = (_clean(item, depth + 1) for item in value)
        return [item for item in items if item is not None] or None
    raise ValueError(
        "query_context values must be strings, mappings, lists, tuples or None"
    )


def normalize_query_context(value: Mapping[str, object] | None) -> str | None:
    """Snapshot preferences as compact JSON. Empty preferences are equivalent to omission."""
    if value is None:
        return None
    if not isinstance(value, Mapping):
        raise ValueError("query_context must be a mapping or None")
    cleaned = _clean(value, 0)
    if cleaned is None:
        return None
    encoded = json.dumps(
        cleaned, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    if len(encoded) > _MAX_CHARS:
        raise ValueError(
            f"query_context exceeds {_MAX_CHARS} normalized JSON characters"
        )
    return encoded


def _has_content(value: object) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_content(item) for item in value.values())
    if isinstance(value, (Sequence, Set)):
        return any(_has_content(item) for item in value)
    return value is not None


def has_record_content(records: Sequence[Mapping[str, Any]]) -> bool:
    """Check for a populated result value, including numeric zero and False."""
    return any(_has_content(record) for record in records)
