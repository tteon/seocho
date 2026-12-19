"""Directed graph of approved fact revisions. No free-form Cypher."""

from __future__ import annotations
from typing import Any, Mapping, NamedTuple, Protocol
from .types import digest

Data = Mapping[str, Any]


class Graph(Protocol):
    target: str

    def apply(self, ws: str, key: str, seq: int, data: Data) -> None: ...
    def read(self, ws: str, key: str, seq: int, data: Data) -> bool: ...


def _params(ws: str, key: str, seq: int, data: Data) -> dict[str, Any]:
    left, right = data["entity"], data["value"]
    if data["anchor"] == "target":
        left, right = right, left
    return dict(
        ws=ws,
        key=key,
        seq=seq,
        left=digest(ws, data["src"], left),
        right=digest(ws, data["dst"], right),
        kind=data["relation"],
        meaning=data["meaning"],
    )


class InMemoryGraph:
    target = "local"

    def __init__(self) -> None:
        self.paths: dict[tuple[str, str, int], dict[str, Any]] = {}

    def apply(self, ws: str, key: str, seq: int, data: Data) -> None:
        if data["kind"] == "archive":
            for k in list(self.paths):
                if k[:2] == (ws, key) and k[2] < seq:
                    del self.paths[k]
        else:
            self.paths[ws, key, seq] = _params(ws, key, seq, data)

    def read(self, ws: str, key: str, seq: int, data: Data) -> bool:
        return self.paths.get((ws, key, seq)) == _params(ws, key, seq, data)


class _Edge(NamedTuple):
    seq: int
    left: str
    right: str
    kind: str
    meaning: str


def _edge(ws: str, key: str, seq: int, data: Data) -> _Edge:
    p = _params(ws, key, seq, data)
    return _Edge(seq, p["left"], p["right"], p["kind"], p["meaning"])


class IndexedMemoryGraph:
    """Volatile projection for workloads that archive individual fact slots."""

    target = "local:slots"

    def __init__(self) -> None:
        self._slots: dict[tuple[str, str], _Edge | dict[int, _Edge]] = {}

    def apply(self, ws: str, key: str, seq: int, data: Data) -> None:
        slot = (ws, key)
        prior = self._slots.get(slot)
        if data["kind"] == "archive":
            if isinstance(prior, dict):
                for n in [n for n in prior if n < seq]:
                    del prior[n]
                if not prior:
                    del self._slots[slot]
                elif len(prior) == 1:
                    self._slots[slot] = next(iter(prior.values()))
            elif prior is not None and prior.seq < seq:
                del self._slots[slot]
            return

        edge = _edge(ws, key, seq, data)
        if isinstance(prior, dict):
            prior[seq] = edge
        elif prior is not None and prior.seq != seq:
            self._slots[slot] = {prior.seq: prior, seq: edge}
        else:
            self._slots[slot] = edge

    def read(self, ws: str, key: str, seq: int, data: Data) -> bool:
        prior = self._slots.get((ws, key))
        edge = prior.get(seq) if isinstance(prior, dict) else prior
        return edge == _edge(ws, key, seq, data)


class DozerGraph:
    """One isolated Neo4j-compatible projection per journal."""

    _pattern = """(s:OntologyMemoryEndpoint {ws:$ws, slot:$key, seq:$seq, ref:$left})
    -[:ONTOLOGY_MEMORY {kind:$kind, meaning:$meaning}]->
    (t:OntologyMemoryEndpoint {ws:$ws, slot:$key, seq:$seq, ref:$right})"""

    def __init__(self, driver: Any, database: str = "neo4j") -> None:
        self.driver = driver
        self.database = database
        self.target = "ontology:" + database

    def apply(self, ws: str, key: str, seq: int, data: Data) -> None:
        with self.driver.session(database=self.database) as session:
            if data["kind"] == "archive":
                session.run(
                    "MATCH (n:OntologyMemoryEndpoint {ws:$ws,slot:$key}) "
                    "WHERE n.seq < $seq DETACH DELETE n",
                    ws=ws,
                    key=key,
                    seq=seq,
                ).consume()
            else:
                session.run(
                    "MERGE " + self._pattern, _params(ws, key, seq, data)
                ).consume()

    def read(self, ws: str, key: str, seq: int, data: Data) -> bool:
        with self.driver.session(database=self.database) as session:
            row = session.run(
                "MATCH " + self._pattern + " RETURN count(*) AS n",
                _params(ws, key, seq, data),
            ).single(strict=True)
            return row["n"] == 1
