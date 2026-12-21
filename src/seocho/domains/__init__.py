"""Select and compose ontology modules offline, before creating a session."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, replace

from ..cypher_ident import IDENT_RE
from ..ontology import NodeDef, Ontology, RelDef


@dataclass(frozen=True)
class Composition:
    ontology: Ontology
    sources: dict[str, str]
    origins: dict[str, str]

    @property
    def components(self) -> tuple[tuple[str, ...], ...]:
        """Group labels joined by concrete relationships, ignoring edge direction."""
        adjacent: dict[str, set[str]] = {label: set() for label in self.ontology.nodes}
        for edge in self.ontology.relationships.values():
            if "Any" not in (edge.source, edge.target):
                adjacent[edge.source].add(edge.target)
                adjacent[edge.target].add(edge.source)
        groups = []
        seen: set[str] = set()
        for root in sorted(adjacent):
            if root in seen:
                continue
            group = {root}
            pending = [root]
            while pending:
                new = adjacent[pending.pop()] - group
                pending.extend(new)
                group.update(new)
            groups.append(tuple(sorted(group)))
            seen.update(group)
        return tuple(groups)


def list_modules(
    domain: str | None = None, *, topic: str | None = None
) -> list[dict[str, object]]:
    """Show the starter and relevant optional modules, or the full catalog."""
    from .catalog import CATALOG, DOMAINS

    if domain is not None and domain not in DOMAINS:
        raise ValueError(f"Unknown domain {domain!r}. Choose from {', '.join(DOMAINS)}")
    keys = DOMAINS[domain] if domain else tuple(CATALOG)
    rows: list[dict[str, object]] = []
    for key in keys:
        v = CATALOG[key]
        if topic is not None and topic not in v.topics:
            continue
        rows.append(
            dict(
                name=key,
                title=v.title,
                source=v.source,
                topics=list(v.topics),
                starter=bool(domain and key == keys[0]),
                nodes=[n[0] for n in v.classes],
                relationships=[e[0] for e in v.edges],
            )
        )
    return rows


def _normalized(term: NodeDef | RelDef) -> NodeDef | RelDef:
    # Native Python types and their serialized graph types represent the same property.
    return replace(
        term,
        properties={
            key: replace(prop, type=prop.property_type)
            for key, prop in term.properties.items()
        },
    )


def compose_domain(
    base: str | Ontology,
    *,
    include: Iterable[str] = (),
    extensions: Mapping[str, Ontology] | None = None,
    links: Mapping[str, RelDef] | None = None,
) -> Composition:
    """Build one independent draft. Reject conflicting definitions before returning it."""
    from .catalog import BRIDGES, CATALOG, DOMAINS

    if isinstance(include, str):
        raise TypeError("Pass module names as a sequence, e.g. include=['sosa']")
    selected = set(include)
    if isinstance(base, str):
        if base not in DOMAINS:
            raise ValueError(
                f"Unknown domain {base!r}. Choose from {', '.join(DOMAINS)}"
            )
        starter = DOMAINS[base][0]
        selected.add(starter)
        draft = Ontology(base, description=CATALOG[starter].title)
    else:
        draft = base
    unknown = selected.difference(CATALOG)
    if unknown:
        raise ValueError(f"Unknown modules {sorted(unknown)}")
    modules = {key: CATALOG[key].project(key) for key in sorted(selected)}
    sources = {key: CATALOG[key].source for key in modules}
    if isinstance(base, Ontology):
        modules = {"base": base, **modules}
        sources["base"] = f"{base.package_id}@{base.version}"
    for key, ontology in sorted((extensions or {}).items()):
        if not key.strip() or key in CATALOG or key in {"base", "local"}:
            raise ValueError(f"Invalid extension name {key!r}")
        modules[key] = ontology
        sources[key] = f"{ontology.package_id}@{ontology.version}"

    # Keep user links separate so they cannot silently overwrite a curated link.
    local = {
        name: RelDef(source=source, target=target, description=description)
        for pair, (name, source, target, description) in BRIDGES.items()
        if selected.issuperset(pair)
    }
    if links:
        for name, edge in links.items():
            if edge.source == "Any" or edge.target == "Any" or edge.same_as:
                raise ValueError(
                    f"Local link {name!r} requires concrete endpoints and no source IRI"
                )
            if name in local and local[name] != edge:
                raise ValueError(f"Conflicting local link {name!r}")
            local[name] = edge
    modules["local"] = Ontology("local", relationships=local)
    nodes = {}
    relationships = {}
    origins: dict[str, str] = {}
    iris: dict[str, str] = {}
    for key, module in modules.items():
        for kind, items, target in (
            ("node", module.nodes, nodes),
            ("relationship", module.relationships, relationships),
        ):
            for label, term in items.items():
                ref = f"{kind}/{label}"
                for identifier in (label, *term.properties):
                    if not isinstance(identifier, str) or not IDENT_RE.fullmatch(
                        identifier
                    ):
                        raise ValueError(
                            f"{ref} contains invalid characters in {identifier!r}"
                        )
                if isinstance(term, NodeDef):
                    term.validate_identity_keys(ref)
                if label in target:
                    if _normalized(target[label]) != _normalized(term):
                        raise ValueError(
                            f"Conflicting {ref} in {origins[ref]} and {key}"
                        )
                    continue
                if term.same_as:
                    if term.same_as in iris:
                        raise ValueError(
                            f"Duplicate IRI for {iris[term.same_as]} and {ref}"
                        )
                    iris[term.same_as] = ref
                target[label] = deepcopy(term)
                origins[ref] = "local" if key in CATALOG and not term.same_as else key
    result = Ontology(
        draft.name,
        package_id=draft.package_id,
        version=draft.version,
        description=draft.description,
        graph_model=draft.graph_model,
        namespace=draft.namespace,
        nodes=nodes,
        relationships=relationships,
    )
    errors = result.validate()
    if errors:
        raise ValueError("Invalid composition. " + " | ".join(errors))
    return Composition(result, sources, origins)


__all__ = ["Composition", "compose_domain", "list_modules"]
