"""A stand-in for an engine's interpreter that runs a Python script of the test on every system: a shell script on
POSIX, a batch file on Windows (which cannot run a shebang script). The command line it gets is passed whole to the
script."""
from __future__ import annotations

import sys
from pathlib import Path


def write_fake_interpreter(folder: Path, script: Path) -> Path:
    """The executable that runs `script` with this Python and every argument it receives."""
    if sys.platform == "win32":
        launcher = folder / "fake-python.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n@exit /b %ERRORLEVEL%\r\n', encoding="utf-8")
        return launcher
    launcher = folder / "fake-python"
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher
