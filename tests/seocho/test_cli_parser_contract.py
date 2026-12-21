"""Pin the CLI command tree and the CommandGroup extension seam.

Nothing previously called build_parser() from a test, so the largest UX
surface in the repo was refactorable only blind. These tests are the guard
that lets command groups migrate out of cli.py incrementally: the tree
snapshot fails loudly when a command appears, disappears, or moves.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from seocho import cli
from seocho.cli import COMMAND_GROUPS, CommandGroup, LOCAL_COMMANDS, build_parser, register_group

EXPECTED_COMMANDS = {
    "demo", "add", "get", "search", "chat", "ask", "delete", "graphs", "doctor",
    "serve", "stop", "artifacts", "connect", "connectors", "new", "init",
    "index", "local-ask", "status", "compare", "experiment", "bundle",
    "ontology", "serve-http", "run", "sweep", "runs", "traces",
}

EXPECTED_ONTOLOGY_SUBCOMMANDS = {
    "check", "export", "diff", "report", "inspect-owl", "review",
    "datahub", "datahub-queue", "select-guardrail", "datahub-apply", "eval-answers", "learn", "import",
    "templates", "clone", "modules", "compose", "rdf-governance", "bundle", "activate", "status",
    "lease", "lock", "gc", "context", "agent",
}


def _subparsers_action(parser: argparse.ArgumentParser) -> argparse._SubParsersAction:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    raise AssertionError("parser has no subparsers")


def test_command_tree_snapshot() -> None:
    top = _subparsers_action(build_parser())
    assert set(top.choices) == EXPECTED_COMMANDS


def test_ontology_group_snapshot() -> None:
    top = _subparsers_action(build_parser())
    ontology = _subparsers_action(top.choices["ontology"])
    assert set(ontology.choices) == EXPECTED_ONTOLOGY_SUBCOMMANDS


def test_local_commands_are_real_commands() -> None:
    top = _subparsers_action(build_parser())
    assert LOCAL_COMMANDS <= set(top.choices)


@pytest.mark.parametrize("argv", [
    ["ask", "question", "--local"], ["local-ask", "question"],
    ["index", "fixture.jsonl"], ["status"],
    ["bundle", "export", "--output", "fixture.bundle.json"],
])
def test_local_cli_accepts_zai_and_explicit_model(argv: list[str]) -> None:
    args = build_parser().parse_args([*argv, "--provider", "zai"])
    assert args.provider == "zai"
    assert args.model is None  # Let the provider preset/config supply the model.
    args = build_parser().parse_args([*argv, "--provider", "zai", "--model", "glm-4.7"])
    assert args.model == "glm-4.7"


@pytest.mark.parametrize("provider,model", [("zai", "glm-5.1"), ("mara", "MiniMax-M2.7")])
def test_local_client_uses_provider_model_default(
    monkeypatch: pytest.MonkeyPatch, provider: str, model: str,
) -> None:
    from seocho import config_file
    from seocho.store import graph, llm

    captured = {}

    def create_backend(**kwargs: object) -> object:
        captured.update(kwargs)
        captured["effective_model"] = kwargs["model"] or llm.get_provider_spec(kwargs["provider"]).default_model
        return object()

    monkeypatch.setattr(config_file, "load_config", lambda: {})
    monkeypatch.setattr(cli, "_load_local_ontology", lambda path: object())
    monkeypatch.setattr(graph, "Neo4jGraphStore", lambda *args: object())
    monkeypatch.setattr(llm, "create_llm_backend", create_backend)
    monkeypatch.setattr(cli, "Seocho", lambda **kwargs: object())
    cli._build_local_client(build_parser().parse_args(["local-ask", "q", "--provider", provider]))
    assert captured["effective_model"] == model


def test_unknown_command_exits_2() -> None:
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args(["no-such-command"])
    assert excinfo.value.code == 2


def test_version_flag() -> None:
    with pytest.raises(SystemExit) as excinfo:
        build_parser().parse_args(["--version"])
    assert excinfo.value.code == 0


def test_json_flag_convention() -> None:
    """Every subcommand with a JSON output switch accepts ``--json``.

    Historically 24 commands took ``--json`` while run/sweep/traces took only
    ``--output-json`` — whichever a new command copied decided its UX. The
    convention is now: dest ``output_json``, and ``--json`` always works.
    """
    top = _subparsers_action(build_parser())
    offenders = []
    for name, sub in top.choices.items():
        for action in sub._actions:
            if action.dest == "output_json" and "--json" not in action.option_strings:
                offenders.append(name)
    assert not offenders, f"commands whose JSON switch rejects --json: {offenders}"


@pytest.mark.parametrize("json_output", [False, True])
def test_local_ask_output_and_cleanup(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
    json_output: bool,
) -> None:
    answer = '서울: "quoted"\nsecond line'
    calls = []

    class Client:
        def ask(self, question: str, **kwargs: object) -> str:
            calls.append((question, kwargs))
            return answer

        def close(self) -> None:
            calls.append("closed")

    monkeypatch.setattr(cli, "_build_local_client", lambda args: Client())
    argv = ["local-ask", "Question?", "--database", "fixture"]
    if json_output:
        argv.append("--json")
    assert cli.main(argv) == 0
    output = capsys.readouterr().out
    assert (json.loads(output) == {"answer": answer}) if json_output else output == answer + "\n"
    assert calls[0] == ("Question?", {"database": "fixture", "reasoning_mode": False, "repair_budget": 2})
    assert calls[-1] == "closed"


@pytest.fixture
def toy_group():
    calls = {}

    def register(subparsers) -> None:
        parser = subparsers.add_parser("toy", help="toy group")
        toy_sub = parser.add_subparsers(dest="toy_command", required=True)
        echo = toy_sub.add_parser("echo")
        echo.add_argument("value")

    def handle(args: argparse.Namespace) -> int:
        if args.value == "explode":
            raise RuntimeError("toy exploded")
        calls["value"] = args.value
        return 0

    group = CommandGroup(name="toy", register=register, handle=handle)
    register_group(group)
    try:
        yield calls
    finally:
        COMMAND_GROUPS.pop("toy", None)


def test_registered_group_parses_and_dispatches(toy_group) -> None:
    assert cli.main(["toy", "echo", "hello"]) == 0
    assert toy_group == {"value": "hello"}


def test_registered_group_error_is_one_line_and_exit_1(toy_group, capsys) -> None:
    assert cli.main(["toy", "echo", "explode"]) == 1
    err = capsys.readouterr().err
    assert "toy exploded" in err
    assert "Traceback" not in err


def test_debug_flag_prints_traceback(toy_group, capsys) -> None:
    assert cli.main(["--debug", "toy", "echo", "explode"]) == 1
    assert "Traceback" in capsys.readouterr().err


def test_duplicate_group_registration_is_refused(toy_group) -> None:
    with pytest.raises(ValueError, match="already registered"):
        register_group(CommandGroup(name="toy", register=lambda s: None, handle=lambda a: 1))


def test_empty_results_distinguish_search_graphs_and_traces(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    trace_file = tmp_path / "empty.jsonl"
    trace_file.touch()
    for output_json in (False, True):
        cli._print_search_results([], output_json)
        cli._print_graphs([], output_json)
        argv = ["traces", "--path", str(trace_file)]
        if output_json:
            argv.append("--json")
        assert cli.main(argv) == 0

        output = capsys.readouterr()
        assert output.err == ""
        if output_json:
            assert output.out.splitlines() == ["[]", "[]", "[]"]
        else:
            assert output.out.splitlines() == [
                "No search results found.",
                "No configured graph targets found.",
                "No matching trace spans found.",
            ]


def test_demo_runs_without_a_project_or_remote_client(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("offline demo attempted to initialize a client")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "Seocho", unexpected)
    monkeypatch.setattr("seocho.tracing.configure_tracing_from_env", unexpected)
    assert cli.main(["demo"]) == 0
    output = capsys.readouterr().out
    assert "2024  east  200 items  sql" in output
    assert "2025  east  30 items  memory_sql_revised" in output
    assert "2 receipt checks, 0 model calls" in output
    assert "withdrawn" in output and "withheld" in output
    assert not list(tmp_path.iterdir())
