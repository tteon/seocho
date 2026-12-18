"""Directed graph of approved fact revisions. No free-form Cypher."""

from __future__ import annotations
from itertools import groupby
from typing import Any, Mapping, Protocol
from .types import digest

Data = Mapping[str, Any]
Change = tuple[str, int, Data]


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

    def apply_batch(self, ws: str, changes: list[Change]) -> None:
        """Keep archives in sequence. Only independent fact revisions can commute."""
        for kind, group in groupby(changes, key=lambda item: item[2]["kind"]):
            run = list(group)
            if kind != "fact" or len(run) == 1:
                for key, seq, data in run:
                    self.apply(ws, key, seq, data)
                continue

            rows = [_params(ws, key, seq, data) for key, seq, data in run]
            pattern = self._pattern.replace("$", "row.")
            with self.driver.session(database=self.database) as session:
                session.run("UNWIND $rows AS row MERGE " + pattern, rows=rows).consume()

    def read(self, ws: str, key: str, seq: int, data: Data) -> bool:
        with self.driver.session(database=self.database) as session:
            row = session.run(
                "MATCH " + self._pattern + " RETURN count(*) AS n",
                _params(ws, key, seq, data),
            ).single(strict=True)
            return row["n"] == 1
