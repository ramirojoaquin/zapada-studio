"""The single entry point: help, unknown command, dispatch and exit codes."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from zapada import cli
from zapada.runtime import engines

STEP_IDS = (
    "fetch", "app", "analyze", "analyze-track", "set-tempo", "score", "import-score", "mix-proxy", "separate-stems",
    "curate-stems", "separate-vocals", "separate-drums", "separate-others", "lyrics", "transcribe-audio",
    "transcribe-piano-stem", "transcribe-track", "transcribe-tracks", "export-video", "export-audio", "export-work",
    "clean-audio", "render-parts", "detect-mode", "install-piano-sound", "install-tessdata", "install-desktop",
    "update-translations", "chords", "structure", "beats", "install-addon", "install-engines", "check-engines",
    "self-test",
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
    assert cli.main(["no-existe"]) == cli.EXIT_USAGE
    assert "Unknown command: no-existe" in capsys.readouterr().err


def test_it_dispatches_the_command_with_the_rest_of_the_arguments(monkeypatch):
    received = []

    def run(arguments):
        received.append(list(arguments))
        return 7

    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", run))
    assert cli.main(["analyze", "obra", "--x"]) == 7
    assert received == [["obra", "--x"]]


def test_it_sets_the_cuda_allocator_without_overriding_the_user_one(monkeypatch):
    monkeypatch.setitem(cli.COMMANDS, "analyze", cli.Command("analyze", "x", lambda arguments: 0))
    monkeypatch.delenv(cli.CUDA_ALLOCATOR_VARIABLE, raising=False)
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == cli.CUDA_ALLOCATOR_DEFAULT
    monkeypatch.setenv(cli.CUDA_ALLOCATOR_VARIABLE, "otro")
    cli.main(["analyze"])
    assert os.environ[cli.CUDA_ALLOCATOR_VARIABLE] == "otro"


def test_a_module_returns_its_exit_code_and_restores_argv(tmp_path, monkeypatch):
    (tmp_path / "salida_de_prueba.py").write_text("import sys\nsys.exit(int(sys.argv[1]))\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    before = list(sys.argv)
    assert cli.run_module("salida_de_prueba", ["5"]) == 5
    assert sys.argv == before


def test_a_module_that_ends_without_exiting_returns_0(tmp_path, monkeypatch):
    (tmp_path / "termina_bien.py").write_text("VALUE = 1\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    assert cli.run_module("termina_bien", []) == 0


def test_an_exit_with_text_prints_it_and_exits_with_1(capsys):
    assert cli.exit_code_of(SystemExit("falló")) == cli.EXIT_USAGE
    assert "falló" in capsys.readouterr().err
    assert cli.exit_code_of(SystemExit(None)) == 0


def test_python_m_zapada_is_the_same_entry_point():
    result = subprocess.run([*engines.CLI_PROGRAM, "--help"], capture_output=True, text=True, check=False,
                            env={**os.environ, "PYTHONPATH": str(engines.SOURCE_DIR)})
    assert result.returncode == 0 and "transcribe-audio" in result.stdout
