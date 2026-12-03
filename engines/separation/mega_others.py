"""Constantes del Mega de 53 cabezas sobre "otros" (MEGA-02, MEGA-03, MEGA-12, PERF-04, OSS-06).

Sin dependencias pesadas: el modelo (torch) vive en mega_model.py y solo se importa al separar. Esta parte la usan la
etapa y las pruebas del entorno de la app.
"""
from __future__ import annotations

import os

import numpy as np

from zapada.model_downloads import load_models

# Los pesos del Mega (origen, sha256, tamaño y licencia) están en zapada/separation_models.json; bajarlos y
# verificarlos es zapada.model_downloads (OSS-06). Nunca se baja de mirrors de terceros ni se usan los checkpoints por
# cabeza de Hugging Face (sin licencia).
MEGA_MODEL_ID = "mvsep-mega-53"
MEGA_CHECKPOINT = load_models()[MEGA_MODEL_ID].weights
MEGA_CHECKPOINT_NAME = MEGA_CHECKPOINT.name
MEGA_CHECKPOINT_SHA256 = MEGA_CHECKPOINT.sha256
MEGA_CONFIG_NAME = next(model_file.name for model_file in load_models()[MEGA_MODEL_ID].files
                        if model_file is not MEGA_CHECKPOINT)
PASS_SIZE = 8
# Ajuste manual de las cabezas por pasada y de los bloques por pasada del modelo (pruebas de rendimiento).
PASS_SIZE_ENV = "ZAPADA_MEGA_PASS_SIZE"
CHUNK_BATCH_ENV = "ZAPADA_MEGA_CHUNK_BATCH"


def read_tuning() -> tuple[int, int]:
    """Cabezas por pasada y bloques por pasada del modelo; los valores de siempre salvo que el entorno los cambie."""
    return int(os.environ.get(PASS_SIZE_ENV, PASS_SIZE)), int(os.environ.get(CHUNK_BATCH_ENV, 1))
# Cabezas de guitarra: se piden solo como referencia oculta para detectar filtraciones (MEGA-12).
GUITAR_HEADS = ("guitar", "electric-guitar", "acoustic-guitar")
HEAD_LEVEL_FLOOR_DB = -30.0
FADE_RATIO = 10


def windowing_array(window_size: int, fade_size: int) -> np.ndarray:
    """Ventana con subida lineal al inicio y bajada al final (la de MSST para inferencia genérica)."""
    window = np.ones(window_size, dtype=np.float32)
    window[:fade_size] = np.linspace(0, 1, fade_size, dtype=np.float32)
    window[-fade_size:] = np.linspace(1, 0, fade_size, dtype=np.float32)
    return window
