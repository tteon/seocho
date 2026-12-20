"""Embedding-backed grounding scorer (ADR-0101 upgrade) — CI-safe.

Tests the adapter logic (cosine + cache + injectable embedder) with a
fake deterministic embedder, so CI needs no fastembed/model. The real
fastembed path is exercised in the grounding A/B, not here.
"""

from __future__ import annotations

from typing import List, Sequence

from seocho.query.embedding_grounding import EmbeddingScorer, _cosine, make_fastembed_scorer
from seocho.query.ontology_grounding import ground


def _fake_embed(table):
    def embed(texts: Sequence[str]) -> List[List[float]]:
        return [table[t] for t in texts]
    return embed


def test_cosine_basic() -> None:
    assert _cosine([1, 0], [1, 0]) == 1.0
    assert _cosine([1, 0], [0, 1]) == 0.0
    assert _cosine([1, 0], [0, 0]) == 0.0


def test_embedding_scorer_ranks_by_cosine() -> None:
    # 'location' closer to HEADQUARTERED_IN than LED_BY (the lexical miss)
    table = {
        "location": [1.0, 0.0],
        "HEADQUARTERED_IN": [0.9, 0.1],
        "LED_BY": [0.2, 1.0],
    }
    scorer = EmbeddingScorer(_fake_embed(table))
    s_hq = scorer("location", "HEADQUARTERED_IN")
    s_led = scorer("location", "LED_BY")
    assert s_hq > s_led


def test_embedding_scorer_caches() -> None:
    calls = {"n": 0}
    table = {"a": [1.0, 0.0], "b": [0.0, 1.0]}

    def counting_embed(texts):
        calls["n"] += 1
        return [table[t] for t in texts]

    scorer = EmbeddingScorer(counting_embed)
    scorer("a", "b")
    scorer("a", "b")  # second call hits cache for both vectors
    # 2 distinct texts embedded once each = 2 embed calls, not 4
    assert calls["n"] == 2


def test_embedding_scorer_plugs_into_ground() -> None:
    table = {
        "location": [1.0, 0.0, 0.0],
        "HEADQUARTERED_IN": [0.95, 0.1, 0.0],
        "LED_BY": [0.1, 1.0, 0.0],
        "HAS_SUBSIDIARY": [0.0, 0.0, 1.0],
    }
    scorer = EmbeddingScorer(_fake_embed(table))
    ranked = ground(
        "location",
        ["HEADQUARTERED_IN", "LED_BY", "HAS_SUBSIDIARY"],
        top_k=3, threshold=0.5, scorer=scorer,
    )
    assert ranked[0][0] == "HEADQUARTERED_IN"


def test_make_fastembed_scorer_returns_none_or_callable(monkeypatch) -> None:
    import sys

    monkeypatch.setitem(sys.modules, "fastembed", None)
    # Keep the offline suite independent of model downloads.
    s = make_fastembed_scorer()
    assert s is None


def test_batch_preserves_order_and_reuses_duplicate_vectors() -> None:
    captured = []
    table = {"city": [1.0, 0.0], "founded": [0.0, 1.0], "located": [1.0, 0.0]}

    def embed(texts):
        captured.extend(texts)
        return [table[t] for t in texts]

    scorer = EmbeddingScorer(embed)
    assert scorer.score_many("city", ["located", "founded", "located", ""]) == [1, 0, 1, 0]
    assert sorted(captured) == sorted(table)
    assert scorer.score_many("", ["new"]) == [0]
    assert scorer.score_many("new", []) == []
    assert sorted(captured) == sorted(table)


def test_dimension_mismatch_cannot_silently_rank_a_different_model() -> None:
    import pytest

    scorer = EmbeddingScorer(_fake_embed({"city": [1.0], "located": [1.0, 0.0]}))
    with pytest.raises(ValueError):
        ground("city", ["located"], scorer=scorer)


def test_batched_grounding_does_not_change_callable_or_lexical_ties() -> None:
    values = {"q": [1.0, 0.0], "b": [1.0, 0.0], "a": [1.0, 0.0]}
    scorer = EmbeddingScorer(_fake_embed(values))
    assert ground("q", ["b", "a"], scorer=scorer) == [("a", 1.0), ("b", 1.0)]
    assert ground("q", ["b", "a"], scorer=lambda q, c: 0.75, top_k=1) == [("a", 0.75)]


def test_native_batch_dispatch_and_custom_scorer(monkeypatch) -> None:
    from seocho.query import embedding_grounding as module

    calls = []

    def batch(q, v):
        calls.append(len(v))
        return [_cosine(q, item) for item in v]

    monkeypatch.setattr(module, "_native_scores", batch)
    vectors = {"q": [1.0, 0.0], "a": [1.0, 0.0], "b": [0.0, 1.0]}
    assert ground("q", ["a", "b"], scorer=EmbeddingScorer(_fake_embed(vectors))) == [("a", 1.0)]
    assert calls == [2]

    class Custom(EmbeddingScorer):
        def __call__(self, intent, candidate):
            return 0.97

    assert ground("q", ["b"], scorer=Custom(_fake_embed(vectors))) == [("b", 0.97)]
    assert calls == [2]


def test_matrix_reuse_is_local_ordered_and_bounded(monkeypatch):
    from seocho.query import embedding_grounding as module

    builds = []
    calls = []

    class Matrix:
        def __init__(self, vectors):
            self.rows = vectors
            builds.append(len(vectors))

        def scores(self, q):
            return [_cosine(q, v) for v in self.rows]

    def batch(q, vectors):
        calls.append(len(vectors))
        return [_cosine(q, v) for v in vectors]

    monkeypatch.setattr(module, "_native_scores", batch)
    monkeypatch.setattr(module, "_CandidateMatrix", Matrix)
    table = {"a": [1., 0.], "b": [0., 1.]}
    scorer = EmbeddingScorer(_fake_embed(table))
    names = ["a", "", "b"] * 32
    assert scorer.score_many("a", names) == [1., 0., 0.] * 32
    assert builds == [] and calls == [64]
    assert scorer.score_many("b", names) == [0., 0., 1.] * 32
    assert scorer.score_many("a", names) == [1., 0., 0.] * 32
    assert builds == [64]
    assert scorer.score_many("a", names[::-1]) == [0., 0., 1.] * 32
    other = EmbeddingScorer(_fake_embed({"a": [1., 0.], "b": [1., 0.]}))
    assert other.score_many("a", names[::-1]) == [1., 0., 1.] * 32
    assert builds == [64]
    assert scorer.score_many("a", names[::-1]) == [0., 0., 1.] * 32
    assert other.score_many("a", names[::-1]) == [1., 0., 1.] * 32
    assert builds == [64, 64, 64]
    assert calls == [64, 64, 64]
    calls.clear()
    monkeypatch.setattr(module, "_MAX_MATRIX_VALUES", 191)
    assert other.score_many("a", names[::-1]) == [1., 0., 1.] * 32
    assert calls == [64]


def test_repeated_native_scores_match_python_under_concurrent_reordering():
    from concurrent.futures import ThreadPoolExecutor

    table = {"a": [1., 0.], "b": [-1., 0.], "c": [0., 0.], "d": [3., 4.]}
    scorer = EmbeddingScorer(_fake_embed(table))

    def compare(start):
        labels = list(table) * 65
        labels = labels[start:] + labels[:start]
        intent = labels[0]
        assert scorer.score_many(intent, labels) == [scorer(intent, label) for label in labels]

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(compare, range(20)))
