"""Normalize authorized Ossie and Auto Ontology snapshots to physical identities."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, TypeVar

from seocho.memory.agent.types import text

from .role_sql import Clarify

Document = Mapping[str, Any]
Pairs = tuple[tuple[str, str], ...]
Join = tuple[str, str, Pairs]
Location = tuple[str, str]
Component = tuple[Location, Location]
Witness = tuple[bool, str | None, bool | None]

T = TypeVar("T")
K = TypeVar("K")


def _only(items: Iterable[T]) -> T:
    (value,) = items
    return value


def _put(index: dict[K, T], key: K, value: T) -> None:
    if not key or key in index:
        raise Clarify("missing or duplicate identity")
    index[key] = value


def _identifier(name: str | None) -> str:
    if name is None or not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", text(name)):
        raise Clarify("expected a simple identifier")
    return name


@dataclass(frozen=True)
class Term:
    table: str
    primary: tuple[str, ...]
    fields: dict[str, str]


@dataclass
class Projection:
    terms: dict[str, Term]
    joins: set[Join]
    physical: set[Component]
    physical_groups: set[Join]
    semantic: dict[Component, Witness]


def project(native: Document) -> Projection:
    """Use document IDs only for local joins. Exports may renumber them."""
    data, layer = native["data_layer"], native["semantic_layer"]
    tables: dict[str, str] = {}
    keys: dict[str, tuple[str, ...]] = {}
    columns: dict[str, Location] = {}
    attrs: dict[str, Location] = {}
    for db in data["databases"]:
        for schema in db["schemas"]:
            for table in schema["tables"]:
                name = ".".join(
                    map(
                        _identifier,
                        (schema["database_name"], schema["name"], table["name"]),
                    )
                )
                _put(tables, table["id"], name)
                _put(keys, name, tuple(map(_identifier, table["pk"])))
                seen: dict[str, str] = {}
                for col in table["columns"]:
                    column = _identifier(col["name"])
                    _put(seen, column, col["id"])
                    _put(columns, col["id"], (name, column))
                if not set(keys[name]) <= seen.keys() or len(set(keys[name])) != len(
                    keys[name]
                ):
                    raise Clarify("invalid primary key")

    terms: dict[str, Term] = {}
    for term in layer["terms"]:
        owner = tables[_only(term["represents"])]
        fields: dict[str, str] = {}
        for attribute in term["columns_attributes"]:
            location = columns[attribute["column_id"]]
            if location[0] != owner:
                raise Clarify("attribute outside represented table")
            _put(attrs, attribute["id"], location)
            _put(fields, text(attribute["name"]), location[1])
        _put(terms, text(term["name"]), Term(owner, keys[owner], fields))

    joins = set()
    for row in data["joins"]:
        pairs = tuple(
            sorted(
                (_identifier(p["source"]), _identifier(p["target"]))
                for p in row["join_columns"]
            )
        )
        signature = (
            tables[row["source_table_id"]],
            tables[row["target_table_id"]],
            pairs,
        )
        if not pairs or signature in joins:
            raise Clarify("empty or duplicate grouped join")
        joins.add(signature)
    # Unnamed legacy rows cannot establish a constraint boundary. Keep
    # named groups separate, including pairs shared by several constraints.
    physical: set[Component] = set()
    named: dict[tuple[str, str, str], list[tuple[str, str]]] = {}
    for fk in data["foreign_keys"]:
        left = columns[fk["source_column_id"]]
        right = columns[fk["target_column_id"]]
        name = fk.get("constraint_name")
        if name is None:
            if (left, right) in physical:
                raise Clarify("duplicate physical key")
            physical.add((left, right))
        else:
            group = (left[0], right[0], text(name))
            named.setdefault(group, []).append((left[1], right[1]))
    physical_groups: set[Join] = set()
    for (source, target, _), pairs in named.items():
        if len({a for a, _ in pairs}) != len(pairs) or len(
            {b for _, b in pairs}
        ) != len(pairs):
            raise Clarify("duplicate constraint column")
        physical_groups.add((source, target, tuple(sorted(pairs))))
    semantic: dict[Component, Witness] = {}
    for row in layer["semantic_fks"]:
        component = columns[row["column_id"]], attrs[row["column_attribute_id"]]
        enabled, verified = row["use_in_join_paths"], row.get("join_verified")
        if type(enabled) is not bool or (
            verified is not None and type(verified) is not bool
        ):
            raise Clarify("invalid join evidence")
        _put(semantic, component, (enabled, row.get("method"), verified))
    return Projection(terms, joins, physical, physical_groups, semantic)


def _field(field: Document, dataset: str, table: str) -> str | None:
    """Only accept unambiguous pass-through fields. Never evaluate expressions."""
    expr = field["expression"]
    options = [
        e["expression"]
        for e in expr.get("nonportable_dialects", [])
        if e["dialect"] == "ANSI_SQL"
    ]
    if "sql" in expr:
        options.append(expr["sql"])
    if len(set(options)) != 1:
        return None
    qualifier, _, name = options[0].rpartition(".")
    if qualifier not in ("", dataset, table) or not re.fullmatch(
        r"[A-Za-z_][A-Za-z_0-9]*", name
    ):
        return None
    return name


@dataclass
class Model:
    # Keys below are public concept names for bundles, AO term names otherwise.
    nodes: dict[str, str]
    edges: dict[str, Join]
    roles: dict[str, str]


def reconcile(source: Document, terms: dict[str, Term]) -> Model:
    """Align one source model with its converted term projection."""
    bundle = "ontology_mappings" in source
    mapping = _only(source["ontology_mappings"]) if bundle else {}
    model = mapping["semantic_model"] if bundle else source
    owners: dict[str, str] = {}
    datasets: dict[str, str] = {}
    fields: dict[Location, str | None] = {}
    for name, term in terms.items():
        _put(owners, term.table, name)
    for item in model["datasets"]:
        dataset, table = text(item["name"]), item["source"]
        _put(datasets, dataset, table)
        term = terms[owners[table]]
        for field in item["fields"]:
            key = text(field["name"])
            column = _field(field, dataset, table.split(".")[-1])
            _put(fields, (dataset, key), column)
            if key in term.fields and column != term.fields[key]:
                raise Clarify("unresolved or remapped term attribute")

        if any((dataset, k) not in fields for k in term.fields):
            raise Clarify("term attribute outside source model")

    if set(datasets.values()) != owners.keys() or len(datasets) != len(owners):
        raise Clarify("expected one dataset per represented table")

    def physical(dataset: str, key: str) -> str:
        # A legacy physical key may omit its field, but a computed field
        # must never fall through to a same-named physical column.
        return _identifier(fields.get((dataset, key), key))

    for item in model["datasets"]:
        if "primary_key" in item:
            dataset = item["name"]
            primary = tuple(physical(dataset, k) for k in item["primary_key"])
            if primary != terms[owners[datasets[dataset]]].primary:
                raise Clarify("source and converted primary keys disagree")

    edges: dict[str, Join] = {}
    for row in model.get("relationships", []):
        direction = row.get("cardinality", "ManyToOne")
        if direction not in ("ManyToOne", "OneToMany"):
            raise Clarify("unsupported cardinality")
        left, right = ("to", "from") if direction == "OneToMany" else ("from", "to")
        a, b = row[left], row[right]
        src, dst = datasets[a], datasets[b]
        if src == dst or src.split(".")[0] != dst.split(".")[0]:
            raise Clarify("self or cross-database relationship")
        x, y = row[left + "_columns"], row[right + "_columns"]
        if not isinstance(x, list) or not isinstance(y, list):
            raise Clarify("expected key lists")
        pairs = tuple(
            sorted((physical(a, l), physical(b, r)) for l, r in zip(x, y, strict=True))
        )
        if not pairs or any(len({p[i] for p in pairs}) != len(pairs) for i in (0, 1)):
            raise Clarify("empty or repeated key")
        _put(edges, text(row["name"]), (src, dst, pairs))
    if not bundle:
        return Model({name: name for name in terms}, edges, {})
    return _concepts(source, mapping, terms, owners, datasets, fields, edges)


def _shape(item: Document) -> tuple:
    return tuple(
        (r["relationship"], _shape(r)) for r in item.get("referent_mappings", [])
    )


def _concepts(
    source: Document,
    mapping: Document,
    terms: dict[str, Term],
    owners: dict[str, str],
    datasets: dict[str, str],
    fields: dict[Location, str | None],
    edges: dict[str, Join],
) -> Model:
    def leaves(obj: Document) -> Iterable[Location]:
        if "expression" in obj and "referent_mappings" not in obj:
            dataset, field = obj["expression"].split(".")
            yield datasets[dataset], _identifier(fields[dataset, field])
        elif "expression" not in obj:
            for child in obj["referent_mappings"]:
                yield from leaves(child)
        else:
            raise Clarify("ambiguous identity")

    concepts: dict[str, Document] = {}
    nodes: dict[str, str] = {}
    roles: dict[str, str] = {}
    for entity in source["ontology"]:
        if entity["type"] == "EntityType":
            _put(concepts, text(entity["concept"]), entity)
    mapped = [m for m in mapping["concept_mappings"] if m["concept"] in concepts]
    for item in mapped:
        name, obj = item["concept"], _only(item["object_mappings"])
        columns = list(leaves(obj))
        term = owners[_only({table for table, _ in columns})]
        identity = (
            [r["relationship"] for r in obj["referent_mappings"]]
            if "referent_mappings" in obj
            else [obj["expression"].split(".")[1]]
        )
        if (
            identity != concepts[name]["identify_by"]
            or tuple(col for _, col in columns) != terms[term].primary
        ):
            raise Clarify("entity identity differs from term key")
        _put(nodes, name, term)
    if (
        nodes.keys() != concepts.keys()
        or set(nodes.values()) != terms.keys()
        or len(nodes) != len(terms)
    ):
        raise Clarify("incomplete entity mapping")

    for item in mapped:
        name, obj = item["concept"], _only(item["object_mappings"])
        group = _only(item["link_mappings"])
        if group["object_mapping"] != obj:
            raise Clarify("link subject mismatch")
        origin = terms[nodes[name]].table
        assigned: set[str] = set()
        for link in [*obj.get("referent_mappings", []), *group.get("children", [])]:
            role = text(link["relationship"])
            rel = _only(r for r in concepts[name]["relationships"] if r["name"] == role)
            target = _only(rel["roles"])["concept"]
            if target not in nodes:
                continue
            ref = link.get("object_mapping", link)
            if (
                ref.get("concept", target) != target
                or rel["multiplicity"] != "ManyToOne"
            ):
                raise Clarify("inconsistent entity role")
            if role in assigned:
                raise Clarify("duplicate entity role")
            assigned.add(role)

            # A nested key must preserve the destination's referent ordering.
            if "referent_mappings" in ref:
                key = _only(r for r in mapped if r["concept"] == target)
                obj_key = _only(key["object_mappings"])
                if "referent_mappings" in obj_key:
                    expected = _shape(obj_key)
                else:
                    expected = tuple(
                        (role, ()) for role in concepts[target]["identify_by"]
                    )
                if _shape(ref) != expected:
                    raise Clarify("nested role identity mismatch")
            dest = terms[nodes[target]]
            columns = list(leaves(ref))
            if any(table != origin for table, _ in columns):
                raise Clarify("foreign role owner")
            pairs = tuple(
                sorted(zip((col for _, col in columns), dest.primary, strict=True))
            )
            edge = _only(
                k for k, sig in edges.items() if sig == (origin, dest.table, pairs)
            )
            _put(roles, edge, role)
    if roles.keys() != edges.keys():
        raise Clarify("incomplete role mapping")
    return Model(nodes, edges, roles)
