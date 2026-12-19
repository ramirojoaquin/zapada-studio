"""The single entry point: help, unknown command, dispatch and exit codes."""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
from functools import partial
from pathlib import Path

import pytest

from zapada import cli
from zapada.runtime import addons, data_folders, engine_setup, engines
from zapada.works import score_export

STEP_IDS = (
    "fetch", "app", "analyze", "analyze-track", "analyze-tracks", "set-tempo", "score", "import-score", "mix-proxy",
    "separate-stems", "curate-stems", "separate-vocals", "separate-drums", "separate-others", "lyrics",
    "transcribe-piano-stem", "transcribe-track", "transcribe-tracks", "export-video", "export-audio", "export-work",
    "export-score", "render-parts", "install-piano-sound", "install-sounds", "install-tessdata", "install-desktop",
    "update-translations", "chords", "structure", "beats", "install-addon", "install-engines", "check-engines",
    "self-test", "configure-paths", "build-stretch", "sing-lyrics",
)


def test_the_table_keeps_the_step_ids():
    assert set(STEP_IDS) == set(cli.COMMANDS)


def test_each_command_is_written_with_its_name_first():
    for name, command in cli.COMMANDS.items():
        assert command.usage.split()[0] == name


def test_without_arguments_it_shows_the_help_and_exits_with_1(capsys):
    assert cli.main([]) == cli.EXIT_USAGE
    assert "zapada-studio <command>" in capsys.readouterr().out


@pytest.mark.parametrize("word", cli.HELP_WORDS)
def test_the_help_lists_every_command_and_exits_with_0(word, capsys):
    assert cli.main([word]) == 0
    output = capsys.readouterr().out
    assert all(name in output for name in cli.COMMANDS)


def test_an_unknown_command_exits_with_1_and_says_so_on_stderr(capsys):
    assert cli.main(["missing"]) == cli.EXIT_USAGE
    assert "Unknown command: missing" in capsys.readouterr().err


@pytest.mark.usefixtures("isolated_environment")
def test_it_dispatches_the_command_with_the_rest_of_the_arguments(monkeypatch):
    received = []

    def run(arguments):
        received.append(list(arguments))
        return 7

    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", run))
    assert cli.main(["analyze", "work", "--x"]) == 7
    assert received == [["work", "--x"]]


@pytest.mark.usefixtures("isolated_environment")
def test_it_sets_the_cuda_allocator_without_overriding_the_user_one(monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", lambda arguments: 0))
    monkeypatch.delenv(cli.CUDA_ALLOCATOR_VARIABLE, raising=False)
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == cli.CUDA_ALLOCATOR_DEFAULT
    monkeypatch.setenv(cli.CUDA_ALLOCATOR_VARIABLE, "other")
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == "other"


@pytest.mark.usefixtures("isolated_environment")
@pytest.mark.parametrize(("command", "expected"), [("transcribe-tracks", "0"), ("transcribe-track", "0"),
                                                   ("analyze", None)])
def test_the_note_transcription_runs_without_numpy_huge_pages(monkeypatch, command, expected):
    monkeypatch.setitem(cli.COMMANDS, command, cli.Command(command, "x", lambda arguments: 0))
    monkeypatch.delenv(cli.NUMPY_HUGEPAGE_VARIABLE, raising=False)
    cli.main([command])
    assert os.environ.get(cli.NUMPY_HUGEPAGE_VARIABLE) == expected
    monkeypatch.setenv(cli.NUMPY_HUGEPAGE_VARIABLE, "1")
    cli.main([command])
    assert os.environ[cli.NUMPY_HUGEPAGE_VARIABLE] == "1"


def test_a_module_returns_its_exit_code_and_restores_argv(tmp_path, monkeypatch):
    (tmp_path / "emits_code.py").write_text("import sys\nsys.exit(int(sys.argv[1]))\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = list(sys.argv)
    assert cli.run_module("emits_code", ["5"]) == 5
    assert sys.argv == before


def test_a_module_that_ends_without_exiting_returns_0(tmp_path, monkeypatch):
    (tmp_path / "finishes_well.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert cli.run_module("finishes_well", []) == 0


def test_an_exit_with_text_prints_it_and_exits_with_1(capsys):
    assert cli.exit_code_of(SystemExit("failed")) == cli.EXIT_USAGE
    assert "failed" in capsys.readouterr().err
    assert cli.exit_code_of(SystemExit(None)) == 0


def test_python_m_zapada_is_the_same_entry_point():
    result = subprocess.run([*engines.CLI_PROGRAM, "--help"], capture_output=True, text=True, check=False,
                            env={**os.environ, "PYTHONPATH": str(engines.SOURCE_DIR)})
    assert result.returncode == 0 and "transcribe-piano-stem" in result.stdout


class ParserCaptured(BaseException):
    """Raised in place of parsing (not an Exception, so no error handler swallows it) to hand over the parser."""

    def __init__(self, parser: argparse.ArgumentParser):
        super().__init__(parser.prog)
        self.parser = parser


def capture_parser(monkeypatch, run_parsing) -> argparse.ArgumentParser | None:
    """The argparse parser that `run_parsing()` builds, or None when it builds none."""
    def raise_captured(self, *arguments, **options):
        raise ParserCaptured(self)

    monkeypatch.setattr(argparse.ArgumentParser, "parse_args", raise_captured)
    monkeypatch.setattr(argparse.ArgumentParser, "parse_known_args", raise_captured)
    try:
        run_parsing()
    except ParserCaptured as captured:
        return captured.parser
    return None


def flags_of_command(name: str, monkeypatch) -> set[str]:
    """The `--flags` the command accepts: the ones of its argparse parser, or of its hand-written reading."""
    command = cli.COMMANDS[name]
    if name == "self-test":  # reads its arguments by hand: the flags are the literals its source compares
        source = Path(importlib.util.find_spec(command.run.args[0]).origin).read_text(encoding="utf-8")
        return set(re.findall(r'"(--[a-z][a-z-]*)" in arguments', source))
    parser = parser_of_command(name, monkeypatch)
    if parser is None:
        return set()
    return {option for action in parser._actions for option in action.option_strings
            if option.startswith("--") and option != "--help"}


def parser_of_command(name: str, monkeypatch) -> argparse.ArgumentParser | None:
    command = cli.COMMANDS[name]
    if isinstance(command.run, partial) and command.run.func is cli.run_module:
        if name == "app":
            return None  # opens the window and takes no arguments
        origin = importlib.util.find_spec(command.run.args[0]).origin
        code = compile(Path(origin).read_text(encoding="utf-8"), origin, "exec")
        return capture_parser(monkeypatch, lambda: exec(code, {"__name__": "__main__", "__file__": origin}))
    parsing_functions = {
        "lyrics": engines.parse_lyrics_arguments,
        "transcribe-piano-stem": engines.run_transkun_piano_stem,
        "configure-paths": data_folders.run_configure_paths,
        "install-engines": engine_setup.run_install_engines,
        "check-engines": engine_setup.run_check_engines,
        "install-addon": addons.run_install_addon,
        "export-score": lambda arguments: score_export.build_parser().parse_args(arguments),
    }
    if name in parsing_functions:
        return capture_parser(monkeypatch, lambda: parsing_functions[name]([]))
    return None


@pytest.mark.parametrize("name", sorted(cli.COMMANDS))
def test_the_usage_lists_exactly_the_flags_of_its_parser(name, monkeypatch):
    defined = flags_of_command(name, monkeypatch)
    written = set(re.findall(r"--[a-z][a-z-]*", cli.COMMANDS[name].usage))
    assert written == defined
