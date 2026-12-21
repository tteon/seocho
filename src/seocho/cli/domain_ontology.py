"""Discover and compose optional vocabulary projections without a server."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

from ..exceptions import SeochoError


def register(subparsers: argparse._SubParsersAction) -> None:
    modules = subparsers.add_parser(
        "modules", help="List vocabulary projections and their sources"
    )
    modules.add_argument(
        "domain", nargs="?", help="Show recommendations for one starter domain"
    )
    modules.add_argument("--topic", help="Filter by topic, e.g. sensors or provenance")
    modules.add_argument("--json", dest="output_json", action="store_true")

    compose = subparsers.add_parser(
        "compose", help="Combine selected terms into a local ontology draft"
    )
    base = compose.add_mutually_exclusive_group(required=True)
    base.add_argument(
        "domain", nargs="?", help="Starter domain from ontology templates"
    )
    base.add_argument(
        "--schema", type=Path, help="Start from your own SEOCHO YAML or JSON-LD file"
    )
    compose.add_argument("--include", action="append", default=[], metavar="MODULE")
    compose.add_argument(
        "--extend",
        type=Path,
        action="append",
        default=[],
        help="Additional SEOCHO YAML or JSON-LD file",
    )
    compose.add_argument(
        "--link", nargs=3, action="append", default=[], metavar=("TYPE", "FROM", "TO")
    )
    compose.add_argument("--output", type=Path, help="Create a new YAML file")
    compose.add_argument(
        "--json",
        dest="output_json",
        action="store_true",
        help="Print draft and term origins",
    )


def handle(args: argparse.Namespace) -> int:
    from ..domains import compose_domain, list_modules
    from ..ontology import Ontology, RelDef

    if args.ontology_command == "modules":
        rows = list_modules(args.domain, topic=args.topic)
        if args.output_json:
            print(json.dumps(rows, indent=2))
        else:
            for row in rows:
                role = "starter" if row["starter"] else "optional"
                print(
                    f"{row['name']} ({role})  {row['title']}  {', '.join(row['topics'])}"
                )
                print(f"  {row['source']}")
        return 0

    def load_local(path: Path) -> Ontology:
        if path.suffix.lower() not in {".yaml", ".yml", ".jsonld", ".json"}:
            raise SeochoError("Expected a local SEOCHO YAML or JSON-LD schema")
        schema = Ontology.load(path)
        if not schema.nodes and not schema.relationships:
            raise SeochoError(f"No SEOCHO nodes or relationships in {path}")
        return schema

    base = load_local(args.schema) if args.schema else args.domain
    extensions = {}
    for path in args.extend:
        if path.stem in extensions:
            raise SeochoError(f"Repeated extension name {path.stem!r}")
        extensions[path.stem] = load_local(path)
    links = {}
    for name, source, target in args.link:
        if name in links:
            raise SeochoError(f"Repeated link {name!r}")
        links[name] = RelDef(source=source, target=target)
    result = compose_domain(
        base, include=args.include, extensions=extensions, links=links
    )
    components = result.components
    if len(components) > 1:
        groups = " | ".join(", ".join(group) for group in components)
        print(
            f"Warning: disconnected relationship groups ({groups}). "
            "Review the selected modules or add --link TYPE FROM TO if appropriate.",
            file=sys.stderr,
        )
    document = result.ontology.to_dict()
    rendered = yaml.safe_dump(document, sort_keys=False, allow_unicode=True)
    if args.output:
        if args.output.suffix.lower() not in {".yaml", ".yml"}:
            raise SeochoError("Use .yaml or .yml for the ontology draft")
        with args.output.open("x", encoding="utf-8") as stream:
            stream.write(rendered)
    if args.output_json:
        print(
            json.dumps(
                dict(
                    ontology=document,
                    sources=result.sources,
                    origins=result.origins,
                    components=components,
                ),
                indent=2,
                ensure_ascii=False,
            )
        )
    elif args.output:
        print(
            f"Created {args.output}. Validate with seocho ontology check --schema {args.output}"
        )
    else:
        print(rendered, end="")
    return 0
