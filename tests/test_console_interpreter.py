"""Child processes run with python.exe, never pythonw.exe (it has no standard handles), and hide their console
window on Windows only."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from zapada.runtime import engines, processes


def test_pythonw_maps_to_the_python_exe_next_to_it_on_windows(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(Path("bundle") / "python" / "pythonw.exe"))
    assert processes.console_interpreter() == str(Path("bundle") / "python" / "python.exe")


def test_the_name_is_compared_without_regard_to_case(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(Path("bundle") / "PythonW.EXE"))
    assert processes.console_interpreter() == str(Path("bundle") / "python.exe")


@pytest.mark.parametrize(("platform", "executable"), [
    ("win32", str(Path("bundle") / "python.exe")),
    ("linux", "/usr/bin/python3"),
    ("linux", str(Path("bundle") / "pythonw.exe")),
    ("darwin", "/usr/bin/python3"),
])
def test_any_other_interpreter_is_unchanged(monkeypatch, platform, executable):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(sys, "executable", executable)
    assert processes.console_interpreter() == executable


def test_the_engine_interpreter_follows_it_and_keeps_the_override(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(sys, "executable", str(Path("bundle") / "pythonw.exe"))
    assert engines.engine_interpreter({}) == Path("bundle") / "python.exe"
    override = {engines.ENGINE_INTERPRETER_VARIABLE: "other-python"}
    assert engines.engine_interpreter(override) == Path("other-python")


def test_windows_hides_the_console_window(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    assert processes.hidden_window_options() == {"creationflags": 0x08000000}


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_other_systems_add_nothing(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    assert processes.hidden_window_options() == {}
