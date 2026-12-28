"""A failed replacement must leave the previous embedding and metadata searchable."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from seocho.store.vector import FAISSVectorStore, LanceDBVectorStore, VectorStore


class _Backend:
    fault = ""

    def embed(
        self, texts: Sequence[str], *, model: str | None = None
    ) -> list[list[float]]:
        if self.fault == "offline":
            raise RuntimeError("offline")
        rows = [[0.0, 1.0] if text == "beta" else [1.0, 0.0] for text in texts]
        if self.fault == "short":
            return rows[:-1]
        if self.fault == "extra":
            return rows + [rows[0]]
        if self.fault == "width":
            return [row + [0.0] for row in rows]
        if self.fault == "empty":
            return [[] for _ in rows]
        if self.fault in ("nan", "inf", "1e300"):
            rows[-1][0] = float(self.fault)
        return rows


Index = tuple[VectorStore, _Backend]


@pytest.fixture(params=["faiss", "lancedb"])
def index(request: pytest.FixtureRequest, tmp_path: Path) -> Index:
    backend = _Backend()
    store: VectorStore
    if request.param == "faiss":
        pytest.importorskip("faiss")
        store = FAISSVectorStore(embedding_backend=backend)
    else:
        pytest.importorskip("lancedb")
        store = LanceDBVectorStore(
            uri=str(tmp_path), table_name="docs", embedding_backend=backend
        )
    store.add("d1", "alpha", metadata={"edition": 1})
    return store, backend


@pytest.mark.parametrize("batch", [False, True])
@pytest.mark.parametrize(
    "fault", ["offline", "short", "extra", "width", "empty", "nan", "inf", "1e300"]
)
def test_replace_keeps_previous_document_on_bad_embedding(
    index: Index,
    batch: bool,
    fault: str,
) -> None:
    store, backend = index
    backend.fault = fault
    with pytest.raises(RuntimeError if fault == "offline" else ValueError):
        if batch:
            store.add_batch(
                [{"id": "new", "text": "beta"}, {"id": "d1", "text": "beta"}]
            )
        else:
            store.add("d1", "beta")

    backend.fault = ""
    assert store.count() == 1
    assert [(r.id, r.text, r.metadata) for r in store.search("alpha")] == [
        ("d1", "alpha", {"edition": 1})
    ]
    store.add("d1", "beta")
    assert store.count() == 1
    assert [(r.id, r.text) for r in store.search("beta")] == [("d1", "beta")]


def test_batch_update_keeps_other_entries_and_embedding_order(index: Index) -> None:
    store, _ = index
    store.add("keep", "alpha")
    assert (
        store.add_batch([{"id": "new", "text": "alpha"}, {"id": "d1", "text": "beta"}])
        == 2
    )
    assert store.count() == 3
    assert [r.id for r in store.search("beta", limit=1)] == ["d1"]
    assert {r.id for r in store.search("alpha", limit=2)} == {"new", "keep"}


def test_invalid_metadata_leaves_previous_document_searchable(index: Index) -> None:
    store, _ = index
    with pytest.raises(TypeError):
        store.add_batch([{"id": "d1", "text": "beta", "metadata": object()}])
    assert [(r.id, r.text) for r in store.search("alpha")] == [("d1", "alpha")]
