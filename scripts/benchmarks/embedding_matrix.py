"""Compare full EmbeddingScorer calls on synthetic, already embedded vectors.

Run from the repo root with seocho-core installed. Times include Python key
lookup, normalization, native conversions, rounding and result construction.
"""
from __future__ import annotations

import csv
import random
import sys
from time import perf_counter_ns
from unittest.mock import patch

from seocho.query import embedding_grounding as eg


def main() -> None:
    rng = random.Random(53)
    if eg._native_scores is None or eg._CandidateMatrix is None:
        raise SystemExit("Install the current seocho-core wheel first.")
    out = csv.writer(sys.stdout)
    out.writerow(["rows", "round", "method", "ns"])
    for count in (32, 63, 64, 65, 512, 2048, 4096):
        labels = [str(i) for i in range(count)]
        keys = ["q1", "q2"]
        vectors = {k: [rng.uniform(-1, 1) for _ in range(384)] for k in labels + keys}
        scorer = eg.EmbeddingScorer(lambda texts: [vectors[t] for t in texts])
        expected = {q: [scorer(q, item) for item in labels] for q in keys}
        changing = eg.EmbeddingScorer(lambda texts: [vectors[t] for t in texts])
        methods = ["python", "native", "reuse", "build", "first", "churn"]
        for run in range(-4, 31):
            q = keys[run % 2]
            rng.shuffle(methods)
            for method in methods:
                active = changing if method == "churn" else scorer
                offset = run % count if method == "churn" else 0
                items = labels[offset:] + labels[:offset]
                saved = scorer._matrix
                if method == "build":
                    scorer._matrix = (tuple(labels), None)
                if method == "first":
                    scorer._matrix = None
                with patch.object(eg, "_native_scores", None if method == "python" else eg._native_scores), \
                     patch.object(eg, "_CandidateMatrix", None if method == "native" else eg._CandidateMatrix):
                    start = perf_counter_ns()
                    actual = active.score_many(q, items)
                    elapsed = perf_counter_ns() - start
                if method in {"build", "first"}:
                    scorer._matrix = saved
                if actual != expected[q][offset:] + expected[q][:offset]:
                    raise AssertionError((count, run, method))
                if run >= 0:
                    out.writerow([count, run, method, elapsed])


if __name__ == "__main__":
    main()
