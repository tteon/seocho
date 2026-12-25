"""Read a single authorized native Auto Ontology export as discovery metadata."""

from __future__ import annotations

import hashlib
import json
import re
from contextlib import closing
from dataclasses import dataclass, field
from http.client import HTTPConnection, HTTPException, HTTPResponse, HTTPSConnection
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from seocho.memory.agent.types import text
from seocho.semantic_layer._ossie_projection import Join, project

_MAX_BYTES = 4 * 1024 * 1024
_MAX_NODES = 100_000
_MAX_DEPTH = 32
_METHODS = {
    None,
    "declared",
    "llm_pick",
    "value_confirmed",
    "value_match",
    "meaning_judged",
    "extension_key",
}
# Check the native structure before applying defaults. In particular, a typo
# in use_in_join_paths must never turn a disabled edge into an enabled one.
_FIELDS = {
    "databases": {"id", "dialect", "schemas"},
    "schemas": {"id", "name", "database_name", "tables"},
    "tables": {"id", "name", "description", "pk", "type", "columns"},
    "columns": {
        "id",
        "name",
        "description",
        "type",
        "sample_values",
        "is_nullable",
        "is_unique",
    },
    "foreign_keys": {"source_column_id", "target_column_id", "constraint_name"},
    "joins": {"source_table_id", "target_table_id", "join_columns"},
    "join_columns": {"source", "target"},
    "terms": {
        "id",
        "name",
        "description",
        "generation_status",
        "generation_note",
        "represents",
        "columns_attributes",
    },
    "columns_attributes": {"id", "name", "description", "column_id"},
    "semantic_fks": {
        "column_attribute_id",
        "column_id",
        "use_in_join_paths",
        "method",
        "containment",
        "vector_distance",
        "join_verified",
        "rationale",
    },
}
_HINTS = {
    "invalid_database_id": "Choose one exact Auto Ontology database ID.",
    "invalid_base_url": "Use an HTTPS origin or numeric loopback HTTP origin.",
    "invalid_api_key": "Supply a nonempty Auto Ontology API key.",
    "export_unavailable": "Check the export file or Auto Ontology endpoint.",
    "export_denied": "Check Auto Ontology export access for this database.",
    "export_too_large": "Choose a smaller native export within the catalog limits.",
    "invalid_export": "Check native YAML, single-table terms and join references.",
    "database_scope_mismatch": "Export only the requested database ID.",
}


class CatalogError(ValueError):
    """Stable diagnostics without server responses, file paths or credentials."""

    def __init__(self, code: str) -> None:
        self.code = code
        self.hint = _HINTS[code]
        super().__init__(self.hint)


class _Loader(yaml.SafeLoader):
    """Bound composition before constructing Python objects."""

    nodes = depth = 0

    def compose_node(self, parent: Any, index: Any) -> yaml.Node:
        self.nodes += 1
        self.depth += 1
        if self.nodes > _MAX_NODES or self.depth > _MAX_DEPTH:
            raise CatalogError("export_too_large")
        event = self.peek_event()
        if event.anchor is not None or event.tag is not None:
            raise CatalogError("invalid_export")
        node = super().compose_node(parent, index)
        if node.tag == "tag:yaml.org,2002:bool" and node.value.lower() not in (
            "true",
            "false",
        ):
            raise CatalogError("invalid_export")
        # Bound the cost of converting sexagesimal YAML integers.
        if node.tag == "tag:yaml.org,2002:int" and len(node.value) > 256:
            raise CatalogError("export_too_large")
        self.depth -= 1
        return node

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict:
        result = {}
        for key, value in node.value:
            if key.tag != "tag:yaml.org,2002:str" or key.value in result:
                raise CatalogError("invalid_export")
            result[key.value] = self.construct_object(value, deep=deep)
        return result


def _check_scope(database_id: str) -> None:
    # An empty databases array means *all* databases in Auto Ontology.
    if not isinstance(database_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_][A-Za-z0-9_.:-]{0,255}", database_id
    ):
        raise CatalogError("invalid_database_id")


def _rows(parent: dict, key: str) -> list[dict]:
    rows = parent.setdefault(key, [])
    fields = _FIELDS[key]
    if not isinstance(rows, list) or any(
        not isinstance(r, dict) or r.keys() - fields for r in rows
    ):
        raise CatalogError("invalid_export")
    if "id" in fields and len({text(r["id"]) for r in rows}) != len(rows):
        raise CatalogError("invalid_export")
    return rows


def _validate(model: dict, database_id: str) -> None:
    """Apply native defaults and validate references not covered by project()."""
    data, layer = model["data_layer"], model["semantic_layer"]
    if (
        model.keys() - {"data_layer", "semantic_layer", "zones"}
        or not isinstance(data, dict)
        or data.keys() - {"databases", "foreign_keys", "joins"}
        or not isinstance(layer, dict)
        or layer.keys() - {"terms", "semantic_fks", "sql_attributes", "custom_analyses"}
    ):
        raise CatalogError("invalid_export")
    databases = _rows(data, "databases")
    if len(databases) != 1 or databases[0].get("id") != database_id:
        raise CatalogError("database_scope_mismatch")

    schemas = _rows(databases[0], "schemas")
    if len({s["database_name"] for s in schemas}) != 1:
        raise CatalogError("database_scope_mismatch")
    if len({s["name"] for s in schemas}) != len(schemas):
        raise CatalogError("invalid_export")
    columns = {}
    for schema in schemas:
        for table in _rows(schema, "tables"):
            if not isinstance(table.setdefault("pk", []), list):
                raise CatalogError("invalid_export")
            columns[table["id"]] = {c["name"] for c in _rows(table, "columns")}

    _rows(data, "foreign_keys")
    for join in _rows(data, "joins"):
        pairs = _rows(join, "join_columns")
        for side in ("source", "target"):
            names = {p[side] for p in pairs}
            if (
                len(names) != len(pairs)
                or not names <= columns[join[side + "_table_id"]]
            ):
                raise CatalogError("invalid_export")

    terms = _rows(layer, "terms")
    if not terms:
        raise CatalogError("invalid_export")
    for term in terms:
        if not isinstance(term["represents"], list):
            raise CatalogError("invalid_export")
        for item in [term, *_rows(term, "columns_attributes")]:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9-]*", text(item["name"])):
                raise CatalogError("invalid_export")
    for fk in _rows(layer, "semantic_fks"):
        fk.setdefault("use_in_join_paths", True)
        if fk.get("method") not in _METHODS:
            raise CatalogError("invalid_export")


def _groups(joins: set[Join]) -> list[dict[str, Any]]:
    return [
        dict(
            source=source,
            target=target,
            columns=[dict(source=a, target=b) for a, b in pairs],
        )
        for source, target, pairs in sorted(joins)
    ]


def _metadata(raw: bytes, database_id: str) -> dict[str, Any]:
    model = yaml.load(raw.decode("utf-8"), Loader=_Loader)
    if not isinstance(model, dict):
        raise CatalogError("invalid_export")
    _validate(model, database_id)
    view = project(model)
    result: dict[str, Any] = {
        "database_id": database_id,
        "terms": [
            dict(name=name, table=t.table, primary_key=t.primary, fields=t.fields)
            for name, t in sorted(view.terms.items())
        ],
        "joins": _groups(view.joins),
        "foreign_keys": [
            dict(source=".".join(a), target=".".join(b))
            for a, b in sorted(view.physical)
        ],
        "semantic_fks": [
            dict(
                source=".".join(a),
                target=".".join(b),
                use_in_join_paths=enabled,
                method=method,
                join_verified=verified,
            )
            for (a, b), (enabled, method, verified) in sorted(view.semantic.items())
        ],
    }
    # Keep old digests and payloads stable for older or null-name exports.
    if view.physical_groups:
        result["foreign_key_groups"] = _groups(view.physical_groups)
    return result


@dataclass(frozen=True, slots=True, init=False)
class AutoOntologyCatalog:
    """Immutable allowlisted projection. Its digest covers metadata only."""

    _json: str = field(repr=False)

    def __init__(self, raw: bytes, *, database_id: str) -> None:
        _check_scope(database_id)
        if not isinstance(raw, bytes):
            raise CatalogError("invalid_export")
        if len(raw) > _MAX_BYTES:
            raise CatalogError("export_too_large")
        try:
            metadata = _metadata(raw, database_id)
        except CatalogError:
            raise
        except (yaml.YAMLError, KeyError, TypeError, ValueError, OverflowError):
            # Do not chain a parser diagnostic that may contain sample values.
            pass
        else:
            encoded = json.dumps(metadata, sort_keys=True, separators=(",", ":"))
            object.__setattr__(self, "_json", encoded)
            return
        raise CatalogError("invalid_export")

    @property
    def digest(self) -> str:
        return hashlib.sha256(self._json.encode()).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return json.loads(self._json)


def load_catalog(path: str | Path, *, database_id: str) -> AutoOntologyCatalog:
    """Read a host-selected local native YAML file."""
    _check_scope(database_id)
    try:
        file = Path(path)
        if not file.is_file():
            raise CatalogError("export_unavailable")
        with file.open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
    except (TypeError, ValueError, OSError):
        pass
    else:
        return AutoOntologyCatalog(raw, database_id=database_id)
    raise CatalogError("export_unavailable")


def _connection(base_url: str) -> HTTPConnection:
    # Direct connections never use proxy credentials, netrc or redirect handlers.
    if not isinstance(base_url, str) or not re.fullmatch(
        r"https?://(?:[A-Za-z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]{1,5})?/?", base_url
    ):
        raise CatalogError("invalid_base_url")
    try:
        url = urlsplit(base_url)
        if url.hostname and url.port != 0:
            if url.scheme == "https":
                return HTTPSConnection(url.hostname, url.port or 443, timeout=10)
            if ip_address(url.hostname).is_loopback:
                return HTTPConnection(url.hostname, url.port or 80, timeout=10)
    except ValueError:
        pass
    raise CatalogError("invalid_base_url")


def _read_response(response: HTTPResponse) -> bytes:
    if response.status in (401, 403):
        raise CatalogError("export_denied")
    if response.status != 200:
        raise CatalogError("export_unavailable")
    media = response.getheader("Content-Type", "").split(";")[0].lower()
    encoding = response.getheader("Content-Encoding", "identity")
    if (
        media not in ("application/x-yaml", "application/yaml")
        or encoding != "identity"
    ):
        raise CatalogError("invalid_export")
    size = response.getheader("Content-Length")
    if size is not None:
        if not re.fullmatch(r"[0-9]{1,20}", size) or response.chunked:
            raise CatalogError("invalid_export")
        if int(size) > _MAX_BYTES:
            raise CatalogError("export_too_large")
    raw = response.read(_MAX_BYTES + 1)
    if size is not None and len(raw) != int(size):
        raise CatalogError("invalid_export")
    return raw


def fetch_catalog(
    base_url: str, *, database_id: str, api_key: str
) -> AutoOntologyCatalog:
    """Explicitly request native YAML. The server may connect to all sources.

    Hosts must authorize the origin, caller and database before making this call.
    """
    _check_scope(database_id)
    if not isinstance(api_key, str) or not re.fullmatch(r"[!-~]{1,4096}", api_key):
        raise CatalogError("invalid_api_key")
    request = {"databases": [database_id], "format": "auto_ontology"}
    headers = {"Content-Type": "application/json", "x-api-key": api_key}
    try:
        with closing(_connection(base_url)) as conn:
            conn.request("POST", "/api/model/export", json.dumps(request), headers)
            with conn.getresponse() as response:
                raw = _read_response(response)
    except CatalogError:
        raise
    except (HTTPException, OSError, ValueError):
        pass
    else:
        return AutoOntologyCatalog(raw, database_id=database_id)
    raise CatalogError("export_unavailable")
