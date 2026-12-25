"""Synthetic recipient. Only the host can register tickets or publish policy."""

from __future__ import annotations

from contextlib import closing
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from multiprocessing.connection import Connection
from pathlib import Path
import secrets
import socket
import sqlite3

from seocho.memory.agent import Answer, EvidenceApproval, EvidenceSnapshot

from . import initial, WITNESSES

SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots(scope TEXT PRIMARY KEY,seq INTEGER,body TEXT);
CREATE TABLE IF NOT EXISTS tickets(scope TEXT,job TEXT,body TEXT,PRIMARY KEY(scope,job));
CREATE TABLE IF NOT EXISTS effects(scope TEXT,job TEXT,payload TEXT,PRIMARY KEY(scope,job));
"""


def encode(obj: object) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def evidence(state: dict) -> EvidenceSnapshot:
    return replace(
        initial(),
        grant_id="shift-" + str(state["grant"]),
        enabled=state["enabled"],
        conflict=state["conflict"],
        facts=frozenset(state["facts"]),
        value=state["value"],
    )


def decide(approval: EvidenceApproval, original: dict, state: dict, guard: str) -> str:
    """The first three checks are deliberately weaker comparison policies."""
    if guard == "HOST":
        return "allowed"
    current = evidence(state)
    if not current.enabled or current.grant_id != approval.approved.grant_id:
        return "grant"
    if guard == "REV":
        return "allowed" if state["seq"] == original["seq"] else "version"
    if current.conflict or current.value != approval.approved.value:
        return "value"
    if guard == "VALUE":
        return "allowed"
    if guard != "PROOF":
        raise ValueError("Unknown fixture guard")
    return "allowed" if approval.allows(current) else "orphan"


def apply(c: sqlite3.Connection, answer: Answer, path: str, obj: dict) -> dict:
    """Serialize a snapshot change, lookup or first effect on this connection."""
    scope = obj["scope"]
    c.execute("BEGIN IMMEDIATE")
    row = c.execute("SELECT seq,body FROM snapshots WHERE scope=?", (scope,)).fetchone()
    if path == "/publish":
        state = obj["state"]
        if row and row[0] >= state["seq"]:
            if row[0] == state["seq"] and row[1] != encode(state):
                return {"result": "collision"}
            return {"result": "ignored", "seq": row[0]}
        c.execute(
            "INSERT OR REPLACE INTO snapshots VALUES (?,?,?)",
            (scope, state["seq"], encode(state)),
        )
        return {"result": "published", "seq": state["seq"]}
    if not row:
        return {"result": "denied"}
    key = (scope, obj["job"])
    state = json.loads(row[1])
    entry = c.execute(
        "SELECT body FROM tickets WHERE scope=? AND job=?", key
    ).fetchone()
    if path == "/register":
        if entry:
            return {"result": "collision"}
        witnesses = WITNESSES if obj["job"] == "old" else (frozenset({"replacement"}),)
        EvidenceApproval(answer, evidence(state), witnesses)
        ticket = dict(
            state=state, guard=obj["guard"], witnesses=[sorted(p) for p in witnesses]
        )
        c.execute("INSERT INTO tickets VALUES (?,?,?)", (*key, encode(ticket)))
        return {"result": "registered"}
    if not entry or path not in ("/lookup", "/deliver"):
        return {"result": "denied"}
    saved = c.execute(
        "SELECT payload FROM effects WHERE scope=? AND job=?", key
    ).fetchone()
    if saved:
        return {"result": "prior", "receipt": json.loads(saved[0]), "seq": row[0]}
    if path == "/lookup":
        return {"result": "absent", "seq": row[0]}
    ticket = json.loads(entry[0])
    approval = EvidenceApproval(
        answer, evidence(ticket["state"]), tuple(map(frozenset, ticket["witnesses"]))
    )
    reason = decide(approval, ticket["state"], state, ticket["guard"])
    if reason != "allowed":
        return {"result": reason, "seq": row[0]}
    receipt = dict(
        job=obj["job"], value=answer.value, seq=row[0], answer=answer.receipt.answer_id
    )
    c.execute("INSERT INTO effects VALUES (?,?,?)", (*key, encode(receipt)))
    return {"result": "applied", "receipt": receipt, "seq": row[0]}


def serve(
    file: Path, answer: Answer, control: str, worker: str, pipe: Connection
) -> None:
    with closing(sqlite3.connect(file)) as conn:
        conn.executescript(SCHEMA)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: object) -> None:
            pass

        def do_POST(self) -> None:
            privileged = self.path in ("/publish", "/register")
            key = control if privileged else worker
            if not secrets.compare_digest(
                self.headers.get("Authorization", ""), "Bearer " + key
            ):
                self.send_error(403)
                return
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 16384:
                self.send_error(400)
                return
            try:
                data = json.loads(self.rfile.read(size))
                with closing(sqlite3.connect(file, timeout=3)) as c, c:
                    result = apply(c, answer, self.path, data)
            except (KeyError, ValueError, TypeError):
                self.send_error(400)
                return
            # Fault injection is local to the test server, after SQLite COMMIT.
            if (
                self.headers.get("X-Fixture-Drop") == "yes"
                and result["result"] == "applied"
            ):
                self.connection.shutdown(socket.SHUT_RDWR)
                self.close_connection = True
                return
            raw = encode(result).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 0.05
        pipe.send(server.server_port)
        while not pipe.poll():
            server.handle_request()
