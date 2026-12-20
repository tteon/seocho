"""Tests for SharedMemory cache behavior."""

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from ..shared_memory import SharedMemory, MAX_QUERY_CACHE_SIZE


class TestSharedMemoryBasic:
    def test_put_and_get(self):
        mem = SharedMemory()
        mem.put("key1", "value1")
        assert mem.get("key1") == "value1"

    def test_get_missing_key(self):
        mem = SharedMemory()
        assert mem.get("missing") is None
        assert mem.get("missing", "default") == "default"

    def test_cache_query_result(self):
        mem = SharedMemory()
        mem.cache_query_result("kgnormal", "MATCH (n) RETURN n", "[{data}]")
        result = mem.get_cached_query("kgnormal", "MATCH (n) RETURN n")
        assert result == "[{data}]"

    def test_cache_miss(self):
        mem = SharedMemory()
        assert mem.get_cached_query("kgnormal", "MATCH (n) RETURN n") is None

    def test_get_all_results(self):
        mem = SharedMemory()
        mem.put("a", 1)
        mem.put("b", 2)
        results = mem.get_all_results()
        assert results == {"a": 1, "b": 2}

    def test_cache_key_preserves_query_text(self) -> None:
        """Avoid rewriting arbitrary Cypher without a lexer."""
        mem = SharedMemory()
        mem.cache_query_result("db", "  MATCH (n)  RETURN n  ", "result")
        assert mem.get_cached_query("db", "match (n)  return n") is None


class TestSharedMemoryEviction:
    def test_eviction_at_capacity(self):
        mem = SharedMemory()

        # Fill cache to capacity
        for i in range(MAX_QUERY_CACHE_SIZE):
            mem.cache_query_result("db", f"query_{i}", f"result_{i}")

        assert len(mem._query_cache) == MAX_QUERY_CACHE_SIZE

        # Add one more — should evict the oldest
        mem.cache_query_result("db", "query_overflow", "overflow_result")
        assert len(mem._query_cache) == MAX_QUERY_CACHE_SIZE

        # First query should be evicted
        assert mem.get_cached_query("db", "query_0") is None
        # Last query should be present
        assert mem.get_cached_query("db", "query_overflow") == "overflow_result"

    def test_lru_access_prevents_eviction(self):
        mem = SharedMemory()

        # Fill cache
        for i in range(MAX_QUERY_CACHE_SIZE):
            mem.cache_query_result("db", f"query_{i}", f"result_{i}")

        # Access query_0 to make it most recently used
        mem.get_cached_query("db", "query_0")

        # Add one more — should evict query_1 (now oldest), not query_0
        mem.cache_query_result("db", "query_new", "new_result")

        assert mem.get_cached_query("db", "query_0") == "result_0"
        assert mem.get_cached_query("db", "query_1") is None


def test_cypher_identity_retains_literals_labels_and_parameter_types() -> None:
    memory = SharedMemory()
    text = "MATCH (n:Book {title:'Rain'}) RETURN n"
    memory.cache_query_result("library", text, "first")
    for other in (text.replace("Rain", "rain"), text.replace("Book", "book")):
        assert memory.get_cached_query("library", other) is None
    query = "RETURN $x"
    memory.cache_query_result("library", query, "number", params={"x": 1})
    assert memory.get_cached_query("library", query, params={"x": 1}) == "number"
    for value in ("1", True, 1.0, None):
        assert memory.get_cached_query("library", query, params={"x": value}) is None
    assert memory.get_cached_query("library", query) is None


def test_query_tool_retries_failure_and_separates_workspaces() -> None:
    import asyncio
    import json
    from types import SimpleNamespace

    from extraction.agent_factory import AgentFactory, RunContextWrapper, graph_registry

    class Connector:
        calls = 0

        def run_cypher(self, query: str, **kwargs: str) -> str:
            self.calls += 1
            if self.calls == 1:
                return "Error executing Cypher in 'library': temporary"
            return json.dumps([{"id": self.calls}])

    async def run() -> None:
        connector = Connector()
        factory = AgentFactory(connector)
        target = graph_registry.get_graph("kgnormal")
        context = RunContextWrapper(context=SimpleNamespace(shared_memory=SharedMemory()))

        async def ask(workspace: str) -> str:
            agent = factory.create_graph_agent(target, "Book(title)", workspace_id=workspace)
            tool = next(t for t in agent.tools if t.name == "query_graph")
            return await tool.on_invoke_tool(context, json.dumps({"query": "RETURN 1"}))

        assert "temporary" in await ask("one")
        second = await ask("one")
        assert json.loads(second) == [{"id": 2}]
        assert await ask("one") == f"[CACHED] {second}"
        assert json.loads(await ask("two")) == [{"id": 3}]

    asyncio.run(run())
