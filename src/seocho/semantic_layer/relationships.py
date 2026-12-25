"""Host-owned role bindings for one current Auto Ontology export and PG snapshot."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from types import MappingProxyType
from typing import Any, Literal

from seocho.connectors.auto_ontology import AutoOntologyCatalog
from seocho.memory.agent.types import digest, text

from .ossie_import import _foreign_keys
from .role_sql import Catalog, Clarify, CompositeEdge, Edge, Field, Sum, ident
from .verified_sql import Dataset, _Schema


def candidate(
    source: str,
    target: str,
    pairs: tuple[tuple[str, str], ...],
    primary: Mapping[str, tuple[str, ...]],
    kinds: Mapping[tuple[str, str], str],
) -> Edge | CompositeEdge:
    """Check one complete directed join for discovery. This confers no authority."""
    if source == target or not pairs:
        raise Clarify("expected a directed relationship")
    for table in (source, target):
        ident(table)
        key = primary.get(table, ())
        if not key or len(set(key)) != len(key):
            raise Clarify("missing grain")
        for part in key:
            ident(part)
            if kinds.get((table, part)) not in ("TEXT", "INTEGER", "CHAR", "UUID"):
                raise Clarify("unsupported identity")
    if {ref for _, ref in pairs} != set(primary[target]):
        raise Clarify("expected the complete target identity")
    for key_col, ref in pairs:
        ident(key_col)
        if kinds.get((source, key_col)) != kinds[target, ref]:
            raise Clarify("join type")
    if len(pairs) == 1:
        return Edge(source, pairs[0][0], target, pairs[0][1])
    return CompositeEdge(source, target, tuple(sorted(pairs)))


@dataclass(frozen=True)
class Relationship:
    name: str
    source: str
    target: str
    pairs: tuple[tuple[str, str], ...]
    evidence: str
    basis: Literal["foreign_key", "business"] = "foreign_key"


@dataclass(frozen=True, kw_only=True)
class Registry:
    """The trusted host names roles and explicitly opts in to business joins."""

    workspace_id: str
    dataset_id: str
    database_id: str
    fact: str
    roles: tuple[Relationship, ...]

    def bind(
        self,
        db: Any,
        export: AutoOntologyCatalog,
        *,
        fields: Mapping[str, Field],
        sums: Mapping[str, Sum],
        reviewed_definitions: Mapping[str, str] | None = None,
    ) -> Dataset:
        """Rebuild in each read transaction, also at proposal and review.

        By default any catalog change expires the registry. To scope reuse to
        these roles, supply fresh host-reviewed definition revisions for all
        of them. These opaque references never grant access or approve a path.
        """
        meta = export.to_dict()
        if (
            meta["database_id"] != self.database_id
            or not 1 <= len(self.roles) <= 4096
            or len({r.name for r in self.roles}) != len(self.roles)
        ):
            raise Clarify("wrong export scope or ambiguous registry")
        tables = {self.fact, *(t for r in self.roles for t in (r.source, r.target))}
        for table in tables:
            ident(table)
        database, keys = _foreign_keys(db, "public", sorted(tables))
        names = {t: f"{database}.public.{t}" for t in tables}
        by_table = {term["table"]: tuple(term["primary_key"]) for term in meta["terms"]}
        primary = {t: by_table.get(names[t], ()) for t in tables}

        def groups(key: str) -> set[tuple[str, str, tuple[tuple[str, str], ...]]]:
            return {
                (
                    j["source"],
                    j["target"],
                    tuple((p["source"], p["target"]) for p in j["columns"]),
                )
                for j in meta.get(key, ())
            }

        grouped = groups("joins")
        declared = groups("foreign_key_groups")
        physical = {(p["source"], p["target"]) for p in meta["foreign_keys"]}
        semantic = {(p["source"], p["target"]): p for p in meta["semantic_fks"]}
        edges = {}
        witnesses = []
        with closing(db.cursor()) as cursor:
            schema = _Schema(cursor, db)
            kinds = {}
            for table in sorted(tables):
                pk = primary.get(table)
                if not pk:
                    raise Clarify("missing term identity")
                schema.primary(table, pk[0] if len(pk) == 1 else pk)
                for col, (kind, _) in schema.columns(table).items():
                    kinds[table, col] = kind
            for role in self.roles:
                ident(role.name)
                text(role.evidence)
                a, b = names[role.source], names[role.target]
                sig = (a, b, tuple(sorted(role.pairs)))
                if sig not in grouped:
                    raise Clarify("missing grouped join")
                for x, y in role.pairs:
                    pair = (f"{a}.{x}", f"{b}.{y}")
                    witness = semantic.get(pair)
                    if witness and (
                        not witness["use_in_join_paths"]
                        or witness["join_verified"] is False
                    ):
                        raise Clarify("vetoed relationship")
                    if role.basis == "foreign_key":
                        if (sig not in declared and pair not in physical) or keys.get(
                            sig
                        ) is not True:
                            raise Clarify("expected a mandatory validated FK")
                    elif (
                        role.basis != "business"
                        or not witness
                        or witness["join_verified"] is not True
                    ):
                        raise Clarify("missing verified business evidence")
                if reviewed_definitions is not None:
                    pairs = [(f"{a}.{x}", f"{b}.{y}") for x, y in sig[2]]
                    witnesses.append(
                        (
                            role.name,
                            sig in declared,
                            [(p in physical, semantic.get(p)) for p in pairs],
                        )
                    )
                edges[role.name] = candidate(
                    role.source, role.target, role.pairs, primary, kinds
                )
        if any(f.table not in tables for f in fields.values()):
            raise Clarify("field outside registry")
        grain = primary[self.fact]
        identity = {(t, c) for t, key in primary.items() for c in key}
        identity.update((r.source, x) for r in self.roles for x, _ in r.pairs)
        scope = export.digest
        if reviewed_definitions is not None:
            if not isinstance(reviewed_definitions, Mapping):
                raise Clarify("expected a reviewed definition map")
            try:
                refs = {key: text(ref) for key, ref in reviewed_definitions.items()}
            except ValueError as exc:
                raise Clarify("invalid reviewed definition") from exc
            if refs.keys() != edges.keys():
                raise Clarify("expected one reviewed definition per role")
            # Keep all selected table terms. Independent joins to the same
            # tables are omitted unless they contribute evidence to a role.
            selected = set(names.values())
            scope = digest(
                "reviewed-registry-v1",
                self.workspace_id,
                self.dataset_id,
                self.database_id,
                refs,
                sorted(witnesses),
                [t for t in meta["terms"] if t["table"] in selected],
                {k: asdict(v) for k, v in fields.items()},
                {k: asdict(v) for k, v in sums.items()},
            )
        version = digest(
            "registry-v1",
            scope,
            [(t, c, kinds[t, c]) for t, c in sorted(identity)],
            self.fact,
            [asdict(r) for r in sorted(self.roles, key=lambda r: r.name)],
        )
        cat = Catalog(
            version,
            MappingProxyType(edges),
            MappingProxyType(dict(fields)),
            MappingProxyType(dict(sums)),
            MappingProxyType({r.name: r.evidence for r in self.roles}),
        )
        return Dataset(
            text(self.workspace_id),
            text(self.dataset_id),
            self.fact,
            grain[0] if len(grain) == 1 else grain,
            cat,
        )


def fill_roles(
    allowed: Mapping[str, Edge | CompositeEdge],
    retained: tuple[str, ...],
    ranked: tuple[str, ...],
    *,
    pair_limit: int = 3,
) -> tuple[str, ...]:
    """Offer roles for inspection only. Never split a composite or evict a prior choice."""
    if (
        type(pair_limit) is not int
        or not 0 <= pair_limit <= 64
        or len(ranked) > 4096
        or len(retained) > pair_limit
    ):
        raise Clarify("invalid discovery budget")
    result: list[str] = []
    for i, role in enumerate(retained + ranked):
        edge = allowed.get(role)
        if edge is None:
            raise Clarify("unknown or revoked role")
        cost = len(edge.pairs) if isinstance(edge, CompositeEdge) else 1
        if role in result or cost > pair_limit:
            if i < len(retained):
                raise Clarify("invalid retained roles")
            continue
        pair_limit -= cost
        result.append(role)
    return tuple(result)
