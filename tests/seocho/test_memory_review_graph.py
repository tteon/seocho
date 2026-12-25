import hashlib
import json

import pytest

from examples.agent_memory.review_graph import build, replay
from seocho.agent.exchange import AgentExchange
from seocho.dashboard.lineage import ReviewGraph, from_spans
from seocho.cli import traces
from argparse import Namespace


def test_review_uses_only_registered_plans():
    graph = build()
    draft = dict(
        snapshot=graph.snapshot()["snapshot"],
        node="sql",
        choice="Chief executive",
        note="ignored",
        query="DROP TABLE companies",
    )
    assert graph.review(draft)[2] == "ignored"
    for invalid in [[], dict(draft, note=1), dict(draft, note="x" * 601)]:
        with pytest.raises(ValueError):
            graph.review(invalid)
    assert replay(build(), draft) == "Before: Morgan | Proposed: Alex"
    assert "CEO_OF" in replay(graph, dict(draft, node="graph"))
    with pytest.raises(ValueError):
        replay(graph, dict(draft, node="graph", choice="Founder"))
    for bad in [dict(snapshot="old"), dict(choice="custom"), dict(node="proof")]:
        with pytest.raises(ValueError):
            graph.review({**draft, **bad})
    snapshot = graph.snapshot()
    assert any(n["kind"] == "revision" for n in snapshot["nodes"])
    assert "Alex" not in json.dumps(snapshot)
    graph.node("new", "agent", "Additional reviewer")
    with pytest.raises(ValueError):
        graph.review(draft)


def test_scoped_exchange_graph(tmp_path):
    graph = ReviewGraph("w", "r")
    graph.exchange(AgentExchange("1", "w", "r", "A", "B", "ask"))
    graph.exchange(AgentExchange("2", "w", "r", "B", "A", "reply"))
    assert len(graph.snapshot()["edges"]) == 2
    for w, r in [("other", "r"), ("w", "other")]:
        with pytest.raises(ValueError):
            graph.exchange(AgentExchange("id", w, r, "A", "B", "ask"))
    with pytest.raises(ValueError):
        graph.link("missing", "agent:A", "supports")
    graph.node("escaped", "span", "</script><script>bad()</script>")
    path = tmp_path / "test.html"
    graph.write(path)
    assert "<script>bad()" not in path.read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        graph.write(path)


def test_export_ignores_unscoped_and_foreign_spans(tmp_path):
    event = AgentExchange("a", "w", "run", "a", "b", "pass")
    meta = dict(
        event.telemetry_attributes(), trace_id="trace", span_id="b", parent_span_id="a"
    )
    rows = [
        dict(name="agent.exchange", metadata=meta, input={"private": "payload"}),
        dict(
            name="root", metadata=dict(trace_id="trace", workspace_id="w", span_id="a")
        ),
    ]
    for other in [
        dict(workspace_id="elsewhere"),
        dict(trace_id="different"),
        {"seocho.workspace_hash": None},
    ]:
        rows.append(dict(name="secret", metadata={**meta, **other}))
    out = from_spans(rows, "w", "trace").snapshot()
    assert from_spans(rows + rows, "w", "trace").snapshot() == out
    with pytest.raises(ValueError):
        from_spans(rows + [dict(rows[0], name="different")], "w", "trace")
    assert len(out["nodes"]) == 4 and len(out["edges"]) == 3
    assert out["workspace"] == hashlib.sha256(b"w").hexdigest()[:16]
    path = tmp_path / "file.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    output = tmp_path / "graph.html"
    args = Namespace(
        path=path,
        min_latency_ms=None,
        name=None,
        name_contains=None,
        tags=None,
        since=None,
        graph_out=output,
        graph_workspace="w",
        graph_trace="trace",
        output_json=False,
    )
    assert traces.handle(args) == 0
    text = output.read_text(encoding="utf-8")
    assert "payload" not in text and "secret" not in text
    args.graph_workspace = "unknown"
    assert traces.handle(args) == 1


def test_context_distinguishes_provenance_from_review_cycles():
    graph = build()
    assert graph.context("sql", hops=1) == ["sql", "agent:SQL analyst"]
    assert graph.context("proof", relations=["lookup"]) == ["proof", "question"]
    nodes = graph.context("agent:Planner", direction="downstream", hops=12)
    assert {"graph", "sql", "agent:Reviewer"} <= set(nodes)
    assert len(set(nodes)) == len(nodes)
    with pytest.raises(ValueError):
        graph.context("sql", hops=100)
