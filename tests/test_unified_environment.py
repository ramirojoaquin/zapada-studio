"""The single Python environment: the app starts without PyTorch and each engine finds everything it imports in that
same environment (each engine used to have its own and `score` failed with `ModuleNotFoundError: librosa`)."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from zapada.runtime import engines

APP_ENVIRONMENT = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(engines.SOURCE_DIR)}


def run_python(code: str, environment: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], env=environment, capture_output=True, text=True, check=False)


def test_the_app_starts_without_importing_torch():
    """PyTorch costs seconds and gigabytes of memory: only the engines, in their subprocess, load it."""
    result = run_python("import sys, zapada.app.main_window\nassert 'torch' not in sys.modules, 'the app imported "
                        "torch'",
                        APP_ENVIRONMENT)
    assert result.returncode == 0, result.stderr


def test_the_cli_and_the_engine_table_do_not_import_torch():
    result = run_python("import sys, zapada.cli, zapada.runtime.engines\nassert 'torch' not in sys.modules",
                        APP_ENVIRONMENT)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not engines.ENGINES["omr"].is_available(), reason="falta el extra omr (uv sync --extra engines)")
def test_the_score_stage_finds_librosa_and_music21_in_the_same_environment():
    """The separate-environment bug: omr_tools.score_cli imports zapada.transcription.line_audio, which imports
    librosa."""
    path = engines.prepend_path(engines.ENGINES["omr"].directory, engines.SOURCE_DIR, environ=APP_ENVIRONMENT)
    result = run_python("import librosa, music21, beat_this, omr_tools.score_cli, zapada.transcription.line_audio",
                        {**APP_ENVIRONMENT, "PYTHONPATH": path})
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", sorted(engines.ENGINES))
def test_each_engine_runs_with_the_app_python(name):
    engine = engines.ENGINES[name]
    if not engine.is_available():
        pytest.skip("falta el extra del motor (uv sync --extra engines)")
    assert engine.interpreter({}) == Path(sys.executable)
