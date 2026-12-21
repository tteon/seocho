"""The agent command always emits a single JSON document, including failures."""

from __future__ import annotations

import argparse
import os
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
        ("catalog", "Read one database from a native Auto Ontology export"),
    ):
        p = actions.add_parser(name, help=help_text, allow_abbrev=False)
        p.add_argument("--workspace", required=True)
        if name != "catalog":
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
        if name == "catalog":
            source = p.add_mutually_exclusive_group(required=True)
            source.add_argument("--file", type=Path, help="Local native model YAML")
            source.add_argument(
                "--online",
                action="store_true",
                help="Request an operator-enabled API export. The server may contact source systems.",
            )
            p.add_argument(
                "--database", required=True, help="One live catalog database ID"
            )
            p.add_argument(
                "--term", help="Exact term for its fields and adjacent evidence"
            )
            p.add_argument(
                "--digest", help="Required projection SHA-256 for subsequent pages"
            )
            p.add_argument("--offset", type=int, default=0)


def usage_error() -> int:
    error = AgentIssue(
        "invalid_arguments",
        "See seocho ontology agent --help and the selected action's --help.",
    )
    print(OntologyResult("usage", "", {}, error).to_json())
    return 2


def handle(args: argparse.Namespace) -> int:
    try:
        agent = OntologyTools(
            args.workspace, expected_bundle_sha256=getattr(args, "bundle_sha256", None)
        )
    except ValueError:
        return usage_error()
    if args.operation == "describe":
        result = agent.describe(args.bundle)
    elif args.operation == "validate":
        result = agent.validate(args.bundle, args.data)
    elif args.operation == "configure":
        result = agent.configure(args.bundle, socket=args.socket, output=args.output)
    elif args.operation == "lookup":
        result = agent.lookup(args.bundle, args.term, socket=args.socket)
    else:
        # Never let a model select a URL for the operator's credential.
        if args.online and (
            args.database != os.environ.get("SEOCHO_AO_DATABASE_ID")
            or args.workspace != os.environ.get("SEOCHO_AO_WORKSPACE")
        ):
            error = AgentIssue(
                "export_denied", "Check the host workspace and database allowlist."
            )
            print(OntologyResult("catalog", args.workspace, {}, error).to_json())
            return 1
        result = agent.catalog(
            allow_external=os.environ.get("SEOCHO_AO_ALLOW_EXTERNAL") == "1",
            database_id=args.database,
            path=args.file,
            term=args.term,
            base_url=os.environ.get("SEOCHO_AO_URL", "") if args.online else None,
            api_key=os.environ.get("SEOCHO_AO_API_KEY") if args.online else None,
            offset=args.offset,
            expected_digest=args.digest,
        )
    print(result.to_json())
    return 0 if result.ok else 1
