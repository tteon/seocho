"""Embedding-backed scorer for ontology grounding (ADR-0101 upgrade).

The lexical scorer in ``ontology_grounding`` misses non-lexical synonyms
(`location` ↔ `HEADQUARTERED_IN` share no token). An embedding scorer
closes that: cosine over sentence embeddings ranks HEADQUARTERED_IN above
LED_BY for "location" (measured 0.632 vs 0.574 with BAAI/bge-small).

This is an OPTIONAL, LAZY upgrade — fastembed (ONNX, no torch) is not a
hard dependency, and the model is fetched once on first use. The scorer
is injectable (``embed_fn=``) so the adapter logic (cosine + cache) is
unit-testable without the model, and production can swap any embedder.
``make_fastembed_scorer`` returns None when fastembed/model is
unavailable, so callers fall back to the lexical scorer.
"""

from __future__ import annotations

import math
from typing import Callable, Dict, List, Optional, Sequence

try:
    from seocho_core._native import score_candidates as _native_scores
except ImportError:
    _native_scores = None

try:
    from seocho_core._native import CandidateMatrix as _CandidateMatrix
except ImportError:  # Includes older installations with only score_candidates.
    _CandidateMatrix = None

# At most one additional 8 MiB vector buffer per scorer, including norms.
_MAX_MATRIX_VALUES = (8 * 1024 * 1024) // 8

# embed_fn: a batch embedder — list[str] -> list[list[float]].
EmbedFn = Callable[[Sequence[str]], List[List[float]]]


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class EmbeddingScorer:
    """Cosine-similarity scorer over a (lazy, cached) embedder.

    Caches per-text embeddings so the same ontology type names aren't
    re-embedded across calls. Returns a ``(intent, candidate) -> float``
    callable compatible with ``ontology_grounding.ground(scorer=...)``.
    """

    def __init__(self, embed_fn: EmbedFn) -> None:
        self._embed_fn = embed_fn
        self._cache: Dict[str, List[float]] = {}
        self._matrix = None

    def _vec(self, text: str) -> List[float]:
        if text not in self._cache:
            self._cache[text] = list(self._embed_fn([text])[0])
        return self._cache[text]

    def score_many(self, intent: str, candidates: Sequence[str]) -> List[float]:
        """Compute one ranking in a single native call when the extension is available.

        Candidate indices remain local to this request. Unset labels keep
        their zero score and are never sent to the embedding provider.
        """
        scores = [0.0] * len(candidates)
        present = [i for i, text in enumerate(candidates) if text]
        if not intent or not present:
            return scores
        query = self._vec(intent)
        vectors = [self._vec(candidates[i]) for i in present]
        if not query or any(len(v) != len(query) for v in vectors):
            raise ValueError("invalid embedding dimension")
        if _native_scores is None:
            raw = [_cosine(query, v) for v in vectors]
        elif (_CandidateMatrix is not None and len(present) >= 64
              and (len(query) + 1) * len(present) <= _MAX_MATRIX_VALUES):
            # Use one local snapshot across GIL releases. Duplicate labels retain
            # their positions. The embedder and text cache belong to this scorer.
            key = tuple(candidates[i] for i in present)
            snapshot = self._matrix
            if snapshot is None or snapshot[0] != key:
                # A changing candidate list should only pay the one-shot cost.
                self._matrix = (key, None)
                raw = _native_scores(query, vectors)
            else:
                matrix = snapshot[1]
                if matrix is None:
                    matrix = _CandidateMatrix(vectors)
                    self._matrix = (key, matrix)
                raw = matrix.scores(query)
        else:
            raw = _native_scores(query, vectors)
        for i, value in zip(present, raw, strict=True):
            if not math.isfinite(value):
                raise ValueError("invalid embedding score")
            scores[i] = round(value, 4)
        return scores

    def __call__(self, intent: str, candidate: str) -> float:
        if not intent or not candidate:
            return 0.0
        return round(_cosine(self._vec(intent), self._vec(candidate)), 4)


def make_fastembed_scorer(
    model_name: str = "BAAI/bge-small-en-v1.5",
) -> Optional[Callable[[str, str], float]]:
    """Build an EmbeddingScorer backed by fastembed, or None if unavailable.

    Lazy: imports fastembed and loads the model only when called. Any
    failure (missing package, no model download) returns None so the
    caller keeps the lexical scorer — embedding grounding is never a hard
    requirement.
    """
    try:
        from fastembed import TextEmbedding
    except Exception:
        return None

    try:
        model = TextEmbedding(model_name=model_name)
    except Exception:
        return None

    def _embed(texts: Sequence[str]) -> List[List[float]]:
        return [list(v) for v in model.embed(list(texts))]

    return EmbeddingScorer(_embed)
