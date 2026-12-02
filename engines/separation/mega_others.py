"""Constantes y verificación del Mega de 53 cabezas sobre "otros" (MEGA-02, MEGA-03, MEGA-12, PERF-04).

Sin dependencias pesadas: el modelo (torch) vive en mega_model.py y solo se importa al separar. Esta parte la usan la
etapa y las pruebas del entorno de la app.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np

from zapada.errors import CodedError

MEGA_CHECKPOINT_NAME = "mvsep_mega_model_bs_roformer_53_stems_v1.ckpt"
MEGA_CONFIG_NAME = "mvsep_mega_model_bs_roformer_53_stems.yaml"
MEGA_CHECKPOINT_SHA256 = "c62820893bbf86d4e734f966bd142d9157cfc8bb8e79e9d8f9ea553f3ff3519f"
# Origen oficial: release v1.0.21 de Music-Source-Separation-Training (ZFTurbo, MIT). Sin confirmar en la página de la
# release (se vio por fuentes secundarias); nunca se descarga de mirrors de terceros (regla de pesos de F1).
MEGA_CHECKPOINT_ORIGIN = "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21"
# Memoria libre de GPU que pide cada pasada antes de cargar sus cabezas (MEGA-01).
PASS_FREE_VRAM_MB = 3500
PASS_SIZE = 8
# Cabezas de guitarra: se piden solo como referencia oculta para detectar filtraciones (MEGA-12).
GUITAR_HEADS = ("guitar", "electric-guitar", "acoustic-guitar")
HEAD_LEVEL_FLOOR_DB = -30.0
FADE_RATIO = 10


def verify_checkpoint(path: Path) -> None:
    """Falla con código si falta el checkpoint o su sha256 no es el oficial (MEGA-02)."""
    if not path.is_file():
        raise CodedError("mega-checkpoint-missing", path=str(path), origin=MEGA_CHECKPOINT_ORIGIN)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 22), b""):
            digest.update(block)
    if digest.hexdigest() != MEGA_CHECKPOINT_SHA256:
        raise CodedError("mega-checkpoint-hash", path=str(path), origin=MEGA_CHECKPOINT_ORIGIN)


def windowing_array(window_size: int, fade_size: int) -> np.ndarray:
    """Ventana con subida lineal al inicio y bajada al final (la de MSST para inferencia genérica)."""
    window = np.ones(window_size, dtype=np.float32)
    window[:fade_size] = np.linspace(0, 1, fade_size, dtype=np.float32)
    window[-fade_size:] = np.linspace(1, 0, fade_size, dtype=np.float32)
    return window
