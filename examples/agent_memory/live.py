"""Opt-in integration check using disposable Docker services on loopback."""

from __future__ import annotations
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import requests

from runtime.identity import issue_token
from seocho import Seocho
from seocho.memory.agent import (
    EvidenceQuery,
    FactInput,
    PostgresJournal,
    PostgresWorkingMemory,
    Scope,
    encode,
)
from examples.agent_memory.ontology_demo import JAN, FEB, ROUTES, Q, vocabulary


@contextmanager
def container(image: str, port: int, **settings: str) -> Iterator[str]:
    args = [arg for key in settings for arg in ("-e", key)]
    cid = subprocess.check_output(
        [
            "docker",
            "run",
            "--pull=never",
            "--rm",
            "-d",
            "-p",
            f"127.0.0.1::{port}",
            *args,
            image,
        ],
        text=True,
        env={**os.environ, **settings},
    ).strip()
    try:
        address = subprocess.check_output(
            ["docker", "port", cid, f"{port}/tcp"], text=True
        ).strip()
        assert address.startswith("127.0.0.1:")
        yield address
    finally:
        subprocess.run(
            ["docker", "rm", "-f", cid], check=True, stdout=subprocess.DEVNULL
        )


@contextmanager
def server(env: dict[str, str]) -> Iterator[str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        fd = sock.fileno()
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "runtime.ontology_agent_server:create_app",
                "--factory",
                "--fd",
                str(fd),
                "--log-level",
                "warning",
                "--no-access-log",
            ],
            pass_fds=(fd,),
            env={**os.environ, **env},
        )
        try:
            for _ in range(90):
                if process.poll() is not None:
                    raise RuntimeError("Service failed to start")
                try:
                    if (
                        requests.get(
                            url + "/api/ontology-agent/context", timeout=1
                        ).status_code
                        == 401
                    ):
                        break
                except requests.RequestException:
                    pass
                time.sleep(0.2)
            else:
                raise TimeoutError("Service did not authenticate")
            yield url
        finally:
            process.terminate()
            process.wait(timeout=30)


def run(env: dict[str, str]) -> None:
    path = Path(env["SEOCHO_ONTOLOGY_GRANTS"])
    scopes = [
        Scope("alpha", "writer", "intake", "one"),
        Scope("alpha", "writer", "intake", "two"),
        Scope("alpha", "admin", "board", "one"),
        Scope("alpha", "reader", "audit", "one"),
    ]
    grants = [
        dict(
            **asdict(s),
            version="p1",
            sources=["charter", "directory", "board"],
            propose=s.subject == "writer",
            review=s.subject == "admin",
            write=s.subject == "writer",
            notes=True,
            resume_from=["one"] if s.session_id == "two" else [],
        )
        for s in scopes
    ]
    path.write_text(json.dumps(grants))
    sessions = []
    for s in scopes:
        token = issue_token(env["SEOCHO_AUTH_SECRET"], role="user", **asdict(s))
        session = requests.Session()
        session.headers["Authorization"] = "Bearer " + token
        sessions.append(session)
    writer, second, admin, reader = sessions
    prefix = "/api/ontology-agent/"

    def post(s: requests.Session, action: str, **data: Any) -> Any:
        r = s.post(url + prefix + action, json=data, timeout=10)
        r.raise_for_status()
        return r.json()

    def read_note(s: requests.Session) -> str:
        r = s.get(url + prefix + "context", timeout=5)
        r.raise_for_status()
        return r.json()["note"]

    def sdk(s: requests.Session) -> Seocho:
        return Seocho.remote(url, workspace_id="alpha", session=s)

    def wait_for(value: str) -> str:
        for _ in range(60):
            a = sdk(reader).ask_response(Q, evidence=EvidenceQuery())
            if a.response == value:
                return a.answer_envelope["evidence_bundle"]["answer_id"]
            assert not a.response
            time.sleep(0.15)
        raise TimeoutError("Pending projection")

    fact = FactInput("CEO_OF", "target", "Acme", "directory", "row 1", "original", JAN)
    with server(env) as url:
        proposal = post(
            writer,
            "propose",
            ontology=encode(vocabulary()),
            routes=[asdict(r) for r in ROUTES],
            source="charter",
            span="sec1",
            valid_from=JAN.isoformat(),
        )
        post(admin, "approve", candidate=proposal)
        m = sdk(writer).add("Alex", fact=fact)
        original = wait_for("Alex")
        post(writer, "note", value="private working draft")
        assert read_note(reader) == read_note(second) == ""
        assert (
            reader.get(
                url + prefix + "context?workspace_id=beta", timeout=5
            ).status_code
            == 403
        )
        print("PASS authentication, proposal, async sync, SDK and isolation")
    with server(env) as url:
        assert read_note(writer) == "private working draft"
        assert post(second, "resume", previous_session="one") == {"moved": True}
        assert read_note(writer) == "" and read_note(second) == "private working draft"
        assert (
            reader.post(
                url + prefix + "resume", json={"previous_session": "one"}, timeout=5
            ).status_code
            == 403
        )
        post(second, "note", value="")
        assert read_note(second) == ""
        print("PASS restart, explicit transfer, denied transfer and clear")
        r = sdk(reader)
        assert r.ask(Q, evidence=EvidenceQuery(reference=original)) == "Alex"
        sdk(writer).add(
            "Alex",
            fact=replace(
                fact, request_id="reissue", span="row 2", valid_from=FEB, replaces=(1,)
            ),
        )
        reissued = wait_for("Alex")
        assert not r.ask(Q, evidence=EvidenceQuery(reference=original))
        sdk(writer).add(
            "Jane",
            fact=replace(
                fact,
                source="board",
                request_id="correct",
                valid_from=FEB,
                replaces=(2,),
            ),
        )
        wait_for("Jane")
        assert not r.ask(Q, evidence=EvidenceQuery(reference=reissued))
        past = EvidenceQuery(known_at=m.metadata["sequence"], reference=original)
        assert r.ask(Q, evidence=past) == "Alex"
        grants[-1].update(version="p2", sources=["charter"])
        path.write_text(json.dumps(grants))
        assert not r.ask(Q, evidence=past) and not r.ask(Q, evidence=EvidenceQuery())
        print(
            "PASS receipt invalidation, correction, historical lookup and live revocation"
        )
    j = PostgresJournal(env["SEOCHO_POSTGRES_DSN"])
    notes = PostgresWorkingMemory(j, ttl_seconds=1)
    notes.put(scopes[0], "p1", "private working draft")
    assert notes.get(scopes[0], "p1").note
    time.sleep(1.1)
    assert not notes.get(scopes[0], "p1").note
    notes.purge()
    with j.atomic("alpha"):
        assert j.conn.execute("SELECT count(*) FROM working_notes").fetchone() == (0,)
        for table in (
            "agent_memory_revisions",
            "agent_memory_outbox",
            "agent_memory_usage_receipts",
        ):
            query = f"SELECT count(*) FROM {table} e WHERE e::text LIKE %s"
            assert j.conn.execute(query, ("%private working draft%",)).fetchone() == (
                0,
            )
    print("PASS note expiration and absence from shared records")


def main() -> None:
    from neo4j import GraphDatabase
    from neo4j.exceptions import ServiceUnavailable

    password = secrets.token_hex(24)
    with (
        TemporaryDirectory() as tmp,
        container("postgres:16", 5432, POSTGRES_PASSWORD=password) as pg,
        container(
            "graphstack/dozerdb:5.26.3.0",
            7687,
            NEO4J_AUTH="neo4j/" + password,
            NEO4J_server_memory_heap_initial__size="256m",
            NEO4J_server_memory_heap_max__size="512m",
            NEO4J_server_memory_pagecache_size="128m",
        ) as bolt,
        GraphDatabase.driver("bolt://" + bolt, auth=("neo4j", password)) as driver,
    ):
        for _ in range(90):
            try:
                driver.verify_connectivity()
                break
            except ServiceUnavailable:
                time.sleep(1)
        else:
            raise TimeoutError("DozerDB unavailable")
        run(
            dict(
                SEOCHO_AUTH_MODE="token",
                SEOCHO_AUTH_SECRET=secrets.token_hex(32),
                SEOCHO_ONTOLOGY_GRANTS=str(Path(tmp) / "grants.json"),
                DOZERDB_URI="bolt://" + bolt,
                DOZERDB_USER="neo4j",
                DOZERDB_PASSWORD=password,
                SEOCHO_POSTGRES_DSN=f"host=127.0.0.1 port={pg.split(':')[1]} user=postgres password={password}",
            )
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run with assertions enabled")
    main()
