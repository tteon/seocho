"""Ontology memory. Drafts, reviewed meanings and their knowledge cutoffs."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import datetime
import re
from typing import Any, Mapping

from ...ontology import NodeDef, Ontology
from ...ontology.versioning import parse_semver
from ..contracts import MemoryRevision
from .journal import Journal
from .types import Binding, Policy, Scope, digest, effective, interval, now, stamp, text

APPROVED = "vocabulary:approved"


def encode(schema: Ontology) -> dict[str, Any]:
    """Use the node-property codec to preserve constraints on edge properties."""
    data = schema.to_dict()
    for name, rel in schema.relationships.items():
        if rel.properties:
            carrier = Ontology(
                "codec", nodes={"Edge": NodeDef(properties=rel.properties)}
            )
            data["relationships"][name]["properties"] = carrier.to_dict()["nodes"][
                "Edge"
            ]["properties"]
    return data


def decode(data: dict[str, Any]) -> Ontology:
    schema = Ontology.from_dict(deepcopy(data))
    for name, rel in schema.relationships.items():
        props = data["relationships"][name].get("properties", {})
        if props:
            carrier = Ontology.from_dict(
                {"nodes": {"Edge": {"properties": deepcopy(props)}}}
            )
            rel.properties = carrier.nodes["Edge"].properties
    return schema


def prepare(schema: Ontology, routes: tuple[Binding, ...]) -> dict[str, Any]:
    if not schema.version_is_valid() or schema.validate() or not schema.nodes:
        raise ValueError("Invalid ontology, version or node identities")
    data = encode(decode(encode(schema)))
    questions = set()
    rules = []
    for b in routes:
        rel = schema.relationships.get(b.relation)
        if (
            not rel
            or b.anchor not in ("source", "target")
            or not b.questions
            or rel.source not in schema.nodes
            or rel.target not in schema.nodes
        ):
            raise ValueError("A concrete directed relation is required")
        if b.metric:
            text(b.metric)
        for q in b.questions:
            if (
                text(q).count("{entity}") != 1
                or q == "{entity}"
                or q.casefold() in questions
            ):
                raise ValueError("Ambiguous or invalid question pattern")
            questions.add(q.casefold())
        rules.append({**asdict(b), "questions": sorted(b.questions)})
    rules.sort(key=digest)
    if not rules:
        raise ValueError("Missing routes")
    return {"schema": data, "rules": rules}


def fingerprint(body: Mapping[str, Any], *, meaning: bool = False) -> str:
    data = deepcopy(body["schema"])
    data.pop("version")
    for group in ("nodes", "relationships"):
        for item in data[group].values():
            item.pop("degreeHint", None)
            for part in [item, *item.get("properties", {}).values()]:
                if meaning:
                    part.pop("aliases", None)
                for key in (
                    "aliases",
                    "broader",
                    "sourcePhrases",
                    "targetPhrases",
                    "enum",
                ):
                    if key in part:
                        part[key] = sorted(part[key], key=digest)
    if meaning:
        return digest(data)
    return digest(data, body["rules"])


@dataclass(frozen=True)
class Term:
    kind: str
    name: str
    description: str
    aliases: tuple[str, ...]
    source: str = ""
    target: str = ""
    source_role: str = ""
    target_role: str = ""


@dataclass(frozen=True)
class Vocabulary:
    schema: Ontology
    routes: tuple[Binding, ...]
    source: str
    span: str
    sequence: int
    revision: int
    pin: str
    meaning: str
    valid_from: str | None
    valid_until: str | None
    recorded_at: str
    proposed_by: str
    reviewed_by: str

    @property
    def version(self) -> str:
        return self.schema.version

    @property
    def identity(self) -> str:
        return f"{self.version}:{self.pin}"

    def lookup(self, term: str) -> tuple[Term, ...]:
        key = text(term).casefold()
        results = []
        for kind, group in (
            ("concept", self.schema.nodes),
            ("relation", self.schema.relationships),
        ):
            for name, item in group.items():
                if key in {s.casefold() for s in (name, *item.aliases)}:
                    roles = [
                        getattr(item, k, "")
                        for k in ("source", "target", "source_role", "target_role")
                    ]
                    results.append(
                        Term(kind, name, item.description, tuple(item.aliases), *roles)
                    )
        return tuple(results)

    @classmethod
    def load(cls, e: MemoryRevision) -> Vocabulary:
        p = e.payload
        routes = tuple(
            Binding(b["relation"], b["anchor"], tuple(b["questions"]), b["metric"])
            for b in p["rules"]
        )
        return cls(
            decode(p["schema"]),
            routes,
            p["source"],
            p["span"],
            e.sequence,
            e.revision,
            fingerprint(p),
            fingerprint(p, meaning=True),
            p["start"],
            p["end"],
            e.ingested_at,
            p["author"],
            p.get("reviewer", ""),
        )

    def parse(self, question: str) -> tuple[Binding, str] | None:
        matches = []
        for rule in self.routes:
            for q in rule.questions:
                before, after = map(re.escape, q.split("{entity}"))
                found = re.fullmatch(
                    before + r"(.{1,256})" + after, question, flags=re.IGNORECASE
                )
                if found and found[1].strip() == found[1]:
                    matches.append((rule, found[1]))
        return matches[0] if len(matches) == 1 else None


class OntologyMemory:
    def __init__(self, journal: Journal, access: Policy) -> None:
        self.journal = journal
        self.access = access

    def propose(
        self,
        scope: Scope,
        schema: Ontology,
        routes: tuple[Binding, ...],
        *,
        source: str,
        span: str,
        valid_from: datetime,
        valid_until: datetime | None = None,
    ) -> str:
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            grant = self.access(scope)
            if not grant.propose:
                raise PermissionError("Proposal not permitted")
            grant.require(source)
            history = self.journal.history(ws, APPROVED)
            if history:
                grant.require(*history[-1].payload["sources"])
            body = {
                **prepare(schema, routes),
                **interval(valid_from, valid_until),
                "author": scope.subject,
                "source": text(source),
                "span": text(span),
                "base": len(history),
                "kind": "proposal",
            }
            body["sources"] = sorted(
                {source}.union(history[-1].payload["sources"] if history else ())
            )
            key = "proposal:" + digest(ws, body)
            self.journal.append(ws, key, body, key)
            return key

    def _draft(self, scope: Scope, candidate: str) -> MemoryRevision:
        grant = self.access(scope)
        if not grant.review or not candidate.startswith("proposal:"):
            raise PermissionError("Proposal unavailable")
        log = self.journal.history(scope.workspace_id, candidate)
        if not log:
            raise PermissionError("Proposal unavailable")
        grant.require(*log[-1].payload["sources"])
        return log[-1]

    def inspect(self, scope: Scope, candidate: str) -> Vocabulary:
        with self.journal.atomic(scope.workspace_id):
            return Vocabulary.load(self._draft(scope, candidate))

    def approve(self, scope: Scope, candidate: str) -> Vocabulary:
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            p = self._draft(scope, candidate).payload
            if p["author"] == scope.subject:
                raise PermissionError("An independent reviewer is required")
            log = self.journal.history(ws, APPROVED)
            if log and log[-1].payload["candidate"] == candidate:
                return Vocabulary.load(log[-1])
            if len(log) != p["base"]:
                raise ValueError("Stale proposal")
            if log:
                self.access(scope).require(log[-1].provenance_id)
                prior = log[-1].payload["schema"]
                old = parse_semver(prior["version"])
                new = parse_semver(p["schema"]["version"])
                if (
                    prior["package_id"] != p["schema"]["package_id"]
                    or not old
                    or not new
                    or new <= old
                ):
                    raise ValueError("Expected a newer version of the same package")
                current = Vocabulary.load(log[-1])
                if new[0] == old[0] and fingerprint(p, meaning=True) != current.meaning:
                    raise ValueError("Changed meaning requires a major version")
                if new[:2] == old[:2] and fingerprint(p) != current.pin:
                    raise ValueError(
                        "Changed vocabulary requires at least a minor version"
                    )
            data = {
                **p,
                "kind": "approved",
                "reviewer": scope.subject,
                "candidate": candidate,
            }
            return Vocabulary.load(
                self.journal.append(ws, APPROVED, data, "approve:" + candidate)
            )

    def select(self, scope: Scope, at: str, known_at: int | None) -> Vocabulary | None:
        if known_at is not None and (type(known_at) is not int or known_at < 1):
            raise ValueError("Expected a positive knowledge sequence")
        history = self.journal.history(scope.workspace_id, APPROVED)
        for event in reversed(history):
            if (known_at is None or event.sequence <= known_at) and effective(
                event.payload, at
            ):
                self.access(scope).require(*event.payload["sources"])
                return Vocabulary.load(event)
        return None

    def recall(
        self,
        scope: Scope,
        *,
        valid_at: datetime | None = None,
        known_at: int | None = None,
    ) -> Vocabulary | None:
        with self.journal.atomic(scope.workspace_id):
            return self.select(scope, stamp(valid_at or now()), known_at)

    def teach(
        self,
        scope: Scope,
        name: str,
        *,
        version: str,
        source: str,
        span: str,
        valid_from: datetime,
        alias: str = "",
        description: str = "",
        question: str = "",
        anchor: str = "",
    ) -> str:
        """Submit one term change against the current approved head."""
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            prior = self.select(scope, stamp(valid_from), None)
            if not prior or prior.revision != len(self.journal.history(ws, APPROVED)):
                raise ValueError("A current vocabulary is required")
            terms = [t for t in prior.lookup(name) if t.name == name]
            if len(terms) != 1 or not (alias or description or question):
                raise ValueError("Specify one canonical term and a change")
            schema = prior.schema
            schema.version = version
            term = (
                schema.nodes if terms[0].kind == "concept" else schema.relationships
            )[name]
            if alias:
                term.aliases = [*term.aliases, text(alias)]
            if description:
                term.description = text(description, 4096)
            routes = list(prior.routes)
            if question:
                matches = [
                    i
                    for i, b in enumerate(routes)
                    if (b.relation, b.anchor) == (name, anchor)
                ]
                if len(matches) != 1:
                    raise ValueError("Specify one existing direction")
                old = routes[matches[0]]
                routes[matches[0]] = Binding(
                    name, anchor, (*old.questions, text(question)), old.metric
                )
            return self.propose(
                scope,
                schema,
                tuple(routes),
                source=source,
                span=span,
                valid_from=valid_from,
            )

    def timeline(self, scope: Scope, term: str) -> tuple[Vocabulary, ...]:
        ws = scope.workspace_id
        with self.journal.atomic(ws):
            result = []
            for event in self.journal.history(ws, APPROVED):
                if set(event.payload["sources"]) <= self.access(scope).sources:
                    vocab = Vocabulary.load(event)
                    if vocab.lookup(term):
                        result.append(vocab)
            return tuple(result)
