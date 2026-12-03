"""Constantes, descarga y verificación del Mega de 53 cabezas sobre "otros" (MEGA-02, MEGA-03, MEGA-12, PERF-04, OSS-06).

Sin dependencias pesadas: el modelo (torch) vive en mega_model.py y solo se importa al separar. Esta parte la usan la
etapa y las pruebas del entorno de la app.
"""
from __future__ import annotations

import hashlib
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.errors import CodedError

# Origen oficial, verificado en la API de GitHub el 2026-12-02: release v1.0.21 "MVSep Mega 53 Stems model" de
# ZFTurbo/Music-Source-Separation-Training (licencia del repositorio: MIT; la release no declara otra para los pesos).
# El sha256 de cada archivo es el `digest` que publica GitHub para el asset. Nunca se baja de mirrors de terceros ni se
# usan los checkpoints por cabeza de Hugging Face (sin licencia).
MEGA_RELEASE_URL = "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v1.0.21"
MEGA_DOWNLOAD_URL = "https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/download/v1.0.21"
MEGA_CHECKPOINT_NAME = "mvsep_mega_model_bs_roformer_53_stems_v1.ckpt"
MEGA_CONFIG_NAME = "mvsep_mega_model_bs_roformer_53_stems.yaml"
MEGA_CHECKPOINT_SHA256 = "c62820893bbf86d4e734f966bd142d9157cfc8bb8e79e9d8f9ea553f3ff3519f"
MEGA_CONFIG_SHA256 = "7e198062a251587088adb91215a4f44ab59e67bd62fcc805cf54d6e7dfc51103"
DOWNLOAD_BLOCK_BYTES = 1 << 22
DOWNLOAD_TIMEOUT_SECONDS = 60
# Memoria libre de GPU que pide la etapa al empezar y cada pasada antes de cargar sus cabezas (MEGA-01).
PASS_FREE_VRAM_MB = 3500
PASS_SIZE = 8
# Cabezas de guitarra: se piden solo como referencia oculta para detectar filtraciones (MEGA-12).
GUITAR_HEADS = ("guitar", "electric-guitar", "acoustic-guitar")
HEAD_LEVEL_FLOOR_DB = -30.0
FADE_RATIO = 10


@dataclass(frozen=True)
class ModelFile:
    """Un archivo del modelo oficial: nombre, sha256 publicado y URL de descarga en el origen."""

    name: str
    sha256: str

    @property
    def url(self) -> str:
        return f"{MEGA_DOWNLOAD_URL}/{self.name}"


MODEL_FILES = (ModelFile(MEGA_CHECKPOINT_NAME, MEGA_CHECKPOINT_SHA256), ModelFile(MEGA_CONFIG_NAME, MEGA_CONFIG_SHA256))


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(DOWNLOAD_BLOCK_BYTES), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_model_file(path: Path, expected_sha256: str) -> None:
    """Falla con código si falta el archivo o su sha256 no es el oficial (MEGA-02)."""
    if not path.is_file():
        raise CodedError("mega-checkpoint-missing", path=str(path), origin=MEGA_RELEASE_URL)
    if file_sha256(path) != expected_sha256:
        raise CodedError("mega-checkpoint-hash", path=str(path), origin=MEGA_RELEASE_URL)


def verify_checkpoint(path: Path) -> None:
    verify_model_file(path, MEGA_CHECKPOINT_SHA256)


def missing_model_files(directory: Path) -> list[ModelFile]:
    return [model_file for model_file in MODEL_FILES if not (directory / model_file.name).is_file()]


def download_model_file(model_file: ModelFile, directory: Path, on_bytes: Callable[[int, int], None]) -> Path:
    """Baja un archivo del modelo desde su origen oficial a un temporal, lo verifica por sha256 mientras baja y recién
    entonces lo deja con su nombre (OSS-06). Un corte deja solo el temporal, que la próxima vez se vuelve a bajar."""
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / model_file.name
    partial = directory / f"{model_file.name}.part"
    digest = hashlib.sha256()
    try:
        with urllib.request.urlopen(model_file.url, timeout=DOWNLOAD_TIMEOUT_SECONDS) as response, \
                partial.open("wb") as stream:
            total = int(response.headers.get("Content-Length") or 0)
            done = 0
            on_bytes(done, total)
            for block in iter(lambda: response.read(DOWNLOAD_BLOCK_BYTES), b""):
                stream.write(block)
                digest.update(block)
                done += len(block)
                on_bytes(done, total)
    except (urllib.error.URLError, OSError) as error:
        raise CodedError("mega-checkpoint-download", str(error), url=model_file.url) from error
    if digest.hexdigest() != model_file.sha256:
        partial.unlink()
        raise CodedError("mega-checkpoint-hash", path=model_file.url, origin=MEGA_RELEASE_URL)
    partial.replace(target)
    return target


def windowing_array(window_size: int, fade_size: int) -> np.ndarray:
    """Ventana con subida lineal al inicio y bajada al final (la de MSST para inferencia genérica)."""
    window = np.ones(window_size, dtype=np.float32)
    window[:fade_size] = np.linspace(0, 1, fade_size, dtype=np.float32)
    window[-fade_size:] = np.linspace(1, 0, fade_size, dtype=np.float32)
    return window
