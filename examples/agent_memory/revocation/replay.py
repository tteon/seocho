"""Fixed routing scenarios, synthetic approvals and one persistent loopback tool."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection, RemoteDisconnected
from itertools import product
import json
import multiprocessing as mp
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier

from seocho.memory.agent import Answer
from . import answer, CALLER, FACTS, ORDER
from .recipient import encode, serve

GUARDS = ("HOST", "REV", "VALUE", "PROOF")
CASES = tuple("mask_" + "".join(bits) for bits in product("01", repeat=4)) + (
    "new_only",
    "fresh_pair",
    "conflict",
    "disabled",
    "regrant",
    "restart_old",
    "race",
    "lost_reply",
    "lag_evidence",
    "lag_grant",
)


def snapshot(case: str) -> dict:
    facts = list(FACTS)
    if case.startswith("mask_"):
        facts = [f for f, b in zip(FACTS, case[5:], strict=True) if b == "1"]
    if case in ("new_only", "fresh_pair"):
        facts = ["replacement"]
    if case in ("restart_old", "lag_evidence", "lost_reply"):
        facts = []
    supported = (
        ("scan" in facts and "location" in facts)
        or ("signature" in facts and "destination" in facts)
        or "replacement" in facts
    )
    return dict(
        facts=facts,
        value="NORTH" if supported else None,
        conflict=case == "conflict",
        seq=1 if case == "initial" else 3 if case == "regrant" else 2,
        enabled=case not in ("disabled", "lag_grant"),
        grant=3 if case == "regrant" else 2 if case in ("disabled", "lag_grant") else 1,
    )


def expected(case: str) -> list[str]:
    if case == "fresh_pair":
        return ["new"]
    if (
        case in ("race", "lost_reply")
        or case.startswith("mask_11")
        or case.endswith("11")
    ):
        return ["old"]
    return []


class Recipient:
    def __init__(self, file: Path, proposal: Answer) -> None:
        self.file = file
        self.proposal = proposal
        self.control = secrets.token_urlsafe()
        self.worker = secrets.token_urlsafe()
        self.start()

    def start(self) -> None:
        ctx = mp.get_context("spawn")
        self.pipe, child = ctx.Pipe()
        self.process = ctx.Process(
            target=serve,
            args=(self.file, self.proposal, self.control, self.worker, child),
            daemon=True,
        )
        self.process.start()
        child.close()
        if not self.pipe.poll(15):
            self.stop()
            raise TimeoutError("Recipient startup")
        self.port = self.pipe.recv()

    def stop(self) -> None:
        if self.process.is_alive():
            self.pipe.send("quit")
        self.pipe.close()
        self.process.join(5)
        if self.process.is_alive():
            self.process.terminate()
            self.process.join()
        if self.process.exitcode != 0:
            raise RuntimeError("Recipient stopped unexpectedly")

    def call(
        self, path: str, data: dict, *, drop: bool = False, gate: Barrier | None = None
    ) -> dict:
        key = self.control if path in ("/publish", "/register") else self.worker
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if drop:
            headers["X-Fixture-Drop"] = "yes"
        with closing(HTTPConnection("127.0.0.1", self.port, timeout=5)) as conn:
            if gate:
                gate.wait(5)
            conn.request("POST", path, encode(data).encode(), headers)
            try:
                reply = conn.getresponse()
            except RemoteDisconnected:
                if drop:
                    return {"result": "unknown"}
                raise
            if reply.status != 200:
                raise RuntimeError(f"Unexpected status {reply.status}")
            return json.loads(reply.read())


def perform(endpoint: Recipient, case: str, arm: str, pool: ThreadPoolExecutor) -> dict:
    scope = encode([CALLER.workspace_id, CALLER.subject, ORDER, case, arm])
    events = []

    def rpc(path: str, *, drop: bool = False, **fields: object) -> dict:
        reply = endpoint.call(path, dict(scope=scope, **fields), drop=drop)
        event = dict(event=path, **reply)
        if "job" in fields:
            event["job"] = fields["job"]
        events.append(event)
        return reply

    def advance(name: str, *, delay: bool = False) -> dict:
        state = snapshot(name)
        events.append(dict(event="source", state=state))
        if not delay:
            publish(state)
        return state

    def publish(state: dict) -> None:
        if rpc("/publish", state=state)["result"] != "published":
            raise RuntimeError("Snapshot rejected")

    def issue(job: str) -> None:
        if rpc("/register", job=job, guard=arm)["result"] != "registered":
            raise RuntimeError("Approval rejected")

    original = advance("initial")
    issue("old")
    if case == "race":
        gate = Barrier(2)
        futures = [
            pool.submit(
                endpoint.call, "/deliver", dict(scope=scope, job="old"), gate=gate
            )
            for _ in range(2)
        ]
        replies = sorted((f.result(10) for f in futures), key=encode)
        events.extend(dict(event="/deliver", job="old", **r) for r in replies)
    elif case == "lost_reply":
        rpc("/deliver", job="old", drop=True)
        advance(case)
        rpc("/lookup", job="old")
        rpc("/deliver", job="old")
    else:
        if case == "regrant":
            advance("disabled")
        lag = case.startswith("lag_")
        updated = advance(case, delay=lag)
        if case == "restart_old":
            endpoint.stop()
            endpoint.start()
            events.append(dict(event="restart"))
            rpc("/publish", state=original)
        if case == "fresh_pair":
            issue("new")
        rpc("/deliver", job="old")
        if case == "fresh_pair":
            rpc("/deliver", job="new")
        if lag:
            publish(updated)
    with closing(
        sqlite3.connect(endpoint.file.as_uri() + "?mode=ro", uri=True)
    ) as monitor:
        rows = monitor.execute(
            "SELECT job FROM effects WHERE scope=? ORDER BY rowid", (scope,)
        ).fetchall()
    return dict(
        case=case,
        arm=arm,
        events=events,
        actual=[r[0] for r in rows],
        expected=expected(case),
    )


def replay() -> dict:
    proposal = answer()
    if proposal.receipt is None or proposal.value != "NORTH":
        raise RuntimeError("Expected a supported synthetic routing answer")
    with TemporaryDirectory() as folder, ThreadPoolExecutor(2) as pool:
        tool = Recipient(Path(folder).resolve() / "recipient.sqlite", proposal)
        try:
            rows = [perform(tool, c, g, pool) for c in CASES for g in GUARDS]
        finally:
            tool.stop()
    return dict(
        rows=rows,
        answer=proposal.receipt.answer_id,
        refs=proposal.receipt.usage.memory_revision_refs,
        workspace_id=CALLER.workspace_id,
    )
