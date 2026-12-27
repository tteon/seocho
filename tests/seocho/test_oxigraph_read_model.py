from __future__ import annotations

import json
import socket
import threading

from seocho.ontology.oxigraph import OxigraphReadModelClient


def test_unix_socket_client_returns_typed_term_result(tmp_path, monkeypatch):
    # A full pytest temp path can exceed the platform's Unix socket path limit.
    monkeypatch.chdir(tmp_path)
    socket_path = "oxigraph.sock"
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(socket_path)
    listener.listen(1)

    def serve() -> None:
        connection, _ = listener.accept()
        with connection:
            request = json.loads(connection.recv(4096))
            assert request["op"] == "term"
            connection.sendall(json.dumps({"found": True, "uri": "urn:Person", "label": "Person", "bundle_sha256": "abc"}).encode() + b"\n")
        listener.close()

    thread = threading.Thread(target=serve)
    thread.start()
    result = OxigraphReadModelClient(socket_path).lookup_term(
        "Person", workspace_id="default", ontology_context_hash="hash"
    )
    thread.join()
    assert result.found is True
    assert result.uri == "urn:Person"
    assert result.bundle_sha256 == "abc"


def test_scoped_lookup_rejects_wrong_or_absent_receipts(monkeypatch) -> None:
    import pytest
    from seocho.ontology.oxigraph import OxigraphScopeError

    client = OxigraphReadModelClient("unused")
    scope = dict(workspace_id="plant", bundle_sha256="b" * 64, turtle_sha256="a" * 64)
    response = dict(**scope, ok=True, found=False)

    def lookup() -> bool:
        return client.lookup_term(
            "Sensor", workspace_id="plant", ontology_context_hash="b" * 64,
            expected_turtle_sha256="a" * 64,
        ).found

    monkeypatch.setattr(client, "_request", lambda request: response)
    assert lookup() is False
    for key, value in scope.items():
        response.pop(key)
        with pytest.raises(OxigraphScopeError):
            lookup()
        response[key] = "other"
        with pytest.raises(OxigraphScopeError):
            lookup()
        response[key] = value
    response["found"] = "false"
    with pytest.raises(RuntimeError, match="invalid term"):
        lookup()
