"""Bounded private scratch space, deliberately outside the shared journal."""

from __future__ import annotations
from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock
from time import monotonic
from .types import Scope, text


@dataclass(frozen=True)
class Context:
    policy_version: str
    note: str


class WorkingMemory:
    def __init__(self, capacity: int = 1024, ttl_seconds: int = 1800) -> None:
        if capacity < 1 or ttl_seconds < 1:
            raise ValueError("Positive working memory capacity and lifetime required")
        self._ttl = ttl_seconds
        self._capacity = capacity
        self._notes: OrderedDict[tuple[Scope, str], tuple[float, str]] = OrderedDict()
        self._lock = RLock()

    def put(self, scope: Scope, version: str, value: str) -> None:
        with self._lock:
            if value:
                text(value, 2048)
            self._notes.pop((scope, version), None)
            if value:
                self._notes[scope, version] = (monotonic() + self._ttl, value)
                if len(self._notes) > self._capacity:
                    self._notes.popitem(last=False)

    def get(self, scope: Scope, version: str) -> Context:
        with self._lock:
            expires, note = self._notes.get((scope, version), (0, ""))
            if expires <= monotonic():
                self._notes.pop((scope, version), None)
                note = ""
            return Context(version, note)
