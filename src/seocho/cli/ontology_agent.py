"""The agent command always emits a single JSON document, including failures."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import NoReturn

from ..ontology.agent_tools import AgentIssue, OntologyTools, OntologyResult


class AgentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # Never echo bad values or credentials via argparse diagnostics.
        raise SystemExit(usage_error())


def register(subparsers: argparse._SubParsersAction) -> None:
    agent = subparsers.add_parser("agent", help="Inspect ontology evidence (JSON only)")
    actions = agent.add_subparsers(dest="operation", required=True)
    for name, help_text in (
        ("describe", "Show version and SHACL class targets"),
        ("validate", "Check one local Turtle graph with pySHACL"),
        ("configure", "Create a scoped Rust Oxigraph configuration file"),
        ("lookup", "Find one exact label or IRI on a private Oxigraph socket"),
    ):
        p = actions.add_parser(name, help=help_text, allow_abbrev=False)
        p.add_argument("--workspace", required=True)
        p.add_argument("--bundle", type=Path, required=True)
        p.add_argument(
            "--bundle-sha256", help="Expected bundle digest from a trusted registry"
        )
        if name == "validate":
            p.add_argument("--data", type=Path, required=True)
        if name in ("lookup", "configure"):
            p.add_argument("--socket", type=Path, required=True)
        if name == "configure":
            p.add_argument("--output", type=Path, required=True)
        if name == "lookup":
            p.add_argument("--term", required=True)


def usage_error() -> int:
    error = AgentIssue(
        "invalid_arguments",
        "See seocho ontology agent --help and the selected action's --help.",
    )
    print(OntologyResult("usage", "", {}, error).to_json())
    return 2


def handle(args: argparse.Namespace) -> int:
    try:
        agent = OntologyTools(args.workspace, expected_bundle_sha256=args.bundle_sha256)
    except ValueError:
        return usage_error()
    if args.operation == "describe":
        result = agent.describe(args.bundle)
    elif args.operation == "validate":
        result = agent.validate(args.bundle, args.data)
    elif args.operation == "configure":
        result = agent.configure(args.bundle, socket=args.socket, output=args.output)
    else:
        result = agent.lookup(args.bundle, args.term, socket=args.socket)
    print(result.to_json())
    return 0 if result.ok else 1
