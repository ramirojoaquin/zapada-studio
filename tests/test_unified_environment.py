"""El entorno de Python único: la app arranca sin PyTorch y cada motor encuentra todo lo que importa en ese mismo
entorno (antes cada motor tenía el suyo y `score` fallaba con `ModuleNotFoundError: librosa`)."""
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


def test_la_app_arranca_sin_importar_torch():
    """PyTorch pesa segundos y gigas de memoria: solo los motores, en su subproceso, lo cargan."""
    result = run_python("import sys, zapada.app.main_window\nassert 'torch' not in sys.modules, 'la app importó torch'",
                        APP_ENVIRONMENT)
    assert result.returncode == 0, result.stderr


def test_el_cli_y_la_tabla_de_motores_no_importan_torch():
    result = run_python("import sys, zapada.cli, zapada.runtime.engines\nassert 'torch' not in sys.modules", APP_ENVIRONMENT)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(not engines.ENGINES["omr"].is_available(), reason="falta el extra omr (uv sync --extra engines)")
def test_la_etapa_score_encuentra_librosa_y_music21_en_el_mismo_entorno():
    """El bug del entorno separado: omr_tools.score_cli importa zapada.transcription.line_audio, que importa librosa."""
    path = engines.prepend_path(engines.ENGINES["omr"].directory, engines.SOURCE_DIR, environ=APP_ENVIRONMENT)
    result = run_python("import librosa, music21, beat_this, omr_tools.score_cli, zapada.transcription.line_audio",
                        {**APP_ENVIRONMENT, "PYTHONPATH": path})
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", sorted(engines.ENGINES))
def test_cada_motor_corre_con_el_python_de_la_app(name):
    engine = engines.ENGINES[name]
    if not engine.is_available():
        pytest.skip("falta el extra del motor (uv sync --extra engines)")
    assert engine.interpreter({}) == Path(sys.executable)
