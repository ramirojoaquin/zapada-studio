"""Constantes del Mega de 53 cabezas sobre "otros" (MEGA-02, MEGA-03, MEGA-12, PERF-04, OSS-06).

Sin dependencias pesadas: el modelo (torch) vive en mega_model.py y solo se importa al separar. Esta parte la usan la
etapa y las pruebas del entorno de la app.
"""
from __future__ import annotations

import os

import numpy as np

from zapada import resource_budget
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
# Cabezas por pasada: cada pasada repite el tronco, así que más cabezas son menos pasadas (medido en docs/app.md: de 8 a
# 27 cabezas, 2,0 veces más rápido con las mismas pistas). Cada ranura de más cuesta unos 170 MB de VRAM.
PASS_SIZE_ENV = resource_budget.MEGA_PASS_SIZE_ENV
MAX_PASS_SIZE = 27
SLOT_VRAM_MB = 170


def pick_pass_size(free_vram_mb: int | None, base_vram_mb: int) -> int:
    """Cabezas por pasada: las 8 de siempre más las ranuras que caben en la VRAM libre sobre lo que pide la etapa con 8
    (`base_vram_mb`, margen incluido). ZAPADA_MEGA_PASS_SIZE lo fija a mano (la app lo usa en el modo manual)."""
    fixed = os.environ.get(PASS_SIZE_ENV)
    if fixed:
        return max(1, int(fixed))
    if free_vram_mb is None:
        return PASS_SIZE
    return max(PASS_SIZE, min(MAX_PASS_SIZE, PASS_SIZE + (free_vram_mb - base_vram_mb) // SLOT_VRAM_MB))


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
