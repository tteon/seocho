"""Golden parity test for infer_rules_from_nodes.

The fixture ``tests/fixtures/rules_parity.json`` (shared with the Rust unit
test ``rules::tests::test_parity_fixture``) holds raw JSON inputs and the exact
string the pure-Python fallback returns for them. The Rust implementation must
produce the same bytes.

Run with ``python3 -m pytest`` or ``python3 test_parity.py``. If the native
extension is importable it is checked against the fixture as well.
Use ``python3 -I test_parity.py --require-native`` to check an installed wheel
without allowing the source tree to shadow its extension.
``python3 test_parity.py --regen`` rewrites the expected outputs from the
fallback (the reference semantics) after editing the case inputs.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import SkipTest

HERE = Path(__file__).resolve().parent
FIXTURE = HERE.parent.parent / "tests" / "fixtures" / "rules_parity.json"
REQUIRE_NATIVE = __name__ == "__main__" and "--require-native" in sys.argv
if not REQUIRE_NATIVE:
    sys.path.insert(0, str(HERE.parent))

from seocho_core import _fallback  # noqa: E402


def _load():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _run(impl, case):
    return impl(
        case["input"],
        case.get("required_threshold", 0.98),
        case.get("enum_max_size", 20),
    )


def test_fallback_matches_fixture():
    cases = _load()["cases"]
    assert cases
    for case in cases:
        assert _run(_fallback.infer_rules_from_nodes, case) == case["expected"], case["name"]


def test_native_matches_fixture():
    from seocho_core import NATIVE_AVAILABLE

    if not NATIVE_AVAILABLE:
        if REQUIRE_NATIVE:
            raise RuntimeError("installed seocho_core has no usable native extension")
        raise SkipTest("optional seocho_core extension not built")
    from seocho_core import _native

    rows = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0]]
    matrix = _native.CandidateMatrix(rows)
    for query in rows[:2]:
        expected = [_fallback.cosine_similarity(query, row) for row in rows]
        assert _native.score_candidates(query, rows) == expected
        assert matrix.scores(query) == expected

    for case in _load()["cases"]:
        assert _run(_native.infer_rules_from_nodes, case) == case["expected"], case["name"]


def _regen():
    data = _load()
    for case in data["cases"]:
        case["expected"] = _run(_fallback.infer_rules_from_nodes, case)
    FIXTURE.write_text(json.dumps(data, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    if "--regen" in sys.argv[1:]:
        _regen()
    else:
        test_fallback_matches_fixture()
        try:
            test_native_matches_fixture()
        except SkipTest as exc:
            print(f"fallback passed, native skipped ({exc})")
        else:
            print("fallback and native parity passed")
