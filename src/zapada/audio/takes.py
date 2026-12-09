"""Tomas (COMP-04): lo que el usuario graba con el micrófono mientras suena la obra. Sin Qt.

`TakeRecorder` junta los bloques de la entrada de audio y, a cada uno, en qué posición de la obra iba la reproducción.
`align_capture` descuenta la latencia calibrada (COMP-06) y lleva la toma a la línea de tiempo de la obra, y
`save_take` la guarda como un FLAC mono con el silencio de adelante, de modo que el mezclador la lee como cualquier
otra pista (mismo cuadro cero que la obra). `takes.json` lista las tomas (docs/formats.md, "takes.json").
"""
from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from statistics import median

import numpy as np

from zapada.audio.audio_input import AudioInput
from zapada.errors import CodedError
from zapada.works.work import WorkPaths

FORMAT_VERSION = 1
TAKE_PREFIX = "take-"
TAKE_SUBTYPE = "PCM_16"
TIMESTAMP_FORMAT = "%Y%m%d-%H%M%S"
MILLISECONDS = 1000.0


class TakesError(CodedError):
    """takes.json o una toma no se pudo leer o escribir."""


@dataclass(frozen=True)
class Take:
    """Una toma: `file` es relativo a la carpeta de tomas y `start_seconds` dice dónde empieza el sonido en la obra
    (el archivo ya trae ese silencio adelante)."""

    id: str
    name: str
    file: str
    created_at: str
    start_seconds: float
    duration_seconds: float
    latency_ms: float
    sample_rate: int

    @property
    def term(self) -> str:
        """El nombre con que la toma entra al mezclador (clave de su M, S y volumen)."""
        return take_term(self.id)


@dataclass(frozen=True)
class CapturedTake:
    """Lo captado sin alinear: las muestras mono y la posición de la obra en que cayó la primera."""

    samples: np.ndarray
    sample_rate: int
    start_seconds: float


def take_term(take_id: str) -> str:
    return TAKE_PREFIX + take_id


def is_take_term(name: str) -> bool:
    return name.startswith(TAKE_PREFIX)


def take_path(paths: WorkPaths, take: Take) -> Path:
    return paths.takes_dir / take.file


def take_sources(paths: WorkPaths, takes: list[Take]) -> dict[str, Path]:
    """Archivo de cada toma que está en disco, por su nombre en el mezclador."""
    return {take.term: take_path(paths, take) for take in takes if take_path(paths, take).is_file()}


def new_take_id(created: datetime, takes: list[Take]) -> str:
    """Id con la fecha y la hora de la grabación; si ya hay uno igual (2 tomas en el mismo segundo) suma un número."""
    base = created.strftime(TIMESTAMP_FORMAT)
    taken = {take.id for take in takes}
    candidate, number = base, 1
    while candidate in taken:
        number += 1
        candidate = f"{base}-{number}"
    return candidate


def estimate_start_seconds(offsets: list[float]) -> float:
    """Posición de la obra en que cayó la primera muestra, como la mediana de lo que dio cada bloque: la
    reproducción llega a cada bloque con su propio retraso y la mediana lo descarta."""
    return median(offsets) if offsets else 0.0


def align_capture(capture: CapturedTake, latency_seconds: float) -> tuple[np.ndarray, float]:
    """Lleva la captura a la línea de tiempo de la obra. Lo que el músico toca en el segundo t de la obra vuelve por
    el micrófono en t más la latencia (la de ida y vuelta que mide la calibración), así que se descartan esas
    muestras del principio. Devuelve las muestras y el segundo de la obra en que empiezan (nunca negativo)."""
    drop = max(0, round(latency_seconds * capture.sample_rate))
    samples = capture.samples[drop:]
    start = capture.start_seconds
    if start < 0.0:
        samples = samples[round(-start * capture.sample_rate):]
        start = 0.0
    return samples, start


def resample_mono(samples: np.ndarray, sample_rate: int, target_rate: int) -> np.ndarray:
    if sample_rate == target_rate or len(samples) == 0:
        return samples
    import soxr

    return soxr.resample(samples, sample_rate, target_rate, quality="HQ").astype(np.float32)


def read_takes(paths: WorkPaths) -> list[Take]:
    """Lee takes.json; si no existe, no hay tomas."""
    path = paths.takes_file
    if not path.is_file():
        return []
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        if document["version"] != FORMAT_VERSION:
            raise TakesError("takes-version-unsupported", str(document["version"]), path=str(path))
        return [Take(str(entry["id"]), str(entry["name"]), str(entry["file"]), str(entry["created_at"]),
                     float(entry["start_seconds"]), float(entry["duration_seconds"]), float(entry["latency_ms"]),
                     int(entry["sample_rate"])) for entry in document["takes"]]
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise TakesError("takes-unreadable", str(error), path=str(path)) from error


def write_takes(paths: WorkPaths, takes: list[Take]) -> None:
    """Escritura atómica: archivo temporal en la misma carpeta y rename."""
    path = paths.takes_file
    temporary = path.with_name(path.name + ".tmp")
    document = {"version": FORMAT_VERSION, "takes": [
        {"id": take.id, "name": take.name, "file": take.file, "created_at": take.created_at,
         "start_seconds": round(take.start_seconds, 4), "duration_seconds": round(take.duration_seconds, 4),
         "latency_ms": round(take.latency_ms, 2), "sample_rate": take.sample_rate} for take in takes]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(path)) from error


def save_take(paths: WorkPaths, name: str, capture: CapturedTake, latency_ms: float, work_sample_rate: int,
              created: datetime) -> Take:
    """Alinea la captura, la lleva a la frecuencia de la mezcla, la escribe con el silencio de adelante y la suma a
    takes.json. Lanza `take-empty` si no quedó nada que guardar."""
    import soundfile

    samples, start_seconds = align_capture(capture, latency_ms / MILLISECONDS)
    samples = resample_mono(samples, capture.sample_rate, work_sample_rate)
    if len(samples) == 0:
        raise TakesError("take-empty", "no samples after the latency")
    takes = read_takes(paths)
    take_id = new_take_id(created, takes)
    file_name = f"{take_id}.flac"
    lead_frames = round(start_seconds * work_sample_rate)
    path = paths.takes_dir / file_name
    temporary = path.with_name(f".{path.name}.part")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with soundfile.SoundFile(str(temporary), "w", work_sample_rate, 1, TAKE_SUBTYPE, format="FLAC") as target:
            target.write(np.zeros(lead_frames, dtype=np.float32))
            target.write(np.clip(samples, -1.0, 1.0))
        temporary.replace(path)
    except (OSError, RuntimeError) as error:
        temporary.unlink(missing_ok=True)
        raise TakesError("takes-unsaveable", str(error), path=str(path)) from error
    take = Take(take_id, name, file_name, created.isoformat(timespec="seconds"), start_seconds,
                len(samples) / work_sample_rate, latency_ms, work_sample_rate)
    write_takes(paths, [*takes, take])
    return take


def rename_take(paths: WorkPaths, take_id: str, name: str) -> list[Take]:
    takes = read_takes(paths)
    if not any(take.id == take_id for take in takes):
        raise TakesError("take-not-found", take_id)
    renamed = [replace(take, name=name) if take.id == take_id else take for take in takes]
    write_takes(paths, renamed)
    return renamed


def delete_take(paths: WorkPaths, take_id: str) -> list[Take]:
    """Saca la toma de takes.json y borra su archivo."""
    takes = read_takes(paths)
    doomed = next((take for take in takes if take.id == take_id), None)
    if doomed is None:
        raise TakesError("take-not-found", take_id)
    remaining = [take for take in takes if take.id != take_id]
    write_takes(paths, remaining)
    try:
        take_path(paths, doomed).unlink(missing_ok=True)
    except OSError as error:
        raise TakesError("takes-unsaveable", str(error), path=str(take_path(paths, doomed))) from error
    return remaining


class TakeRecorder:
    """Graba la entrada de audio mientras suena la obra. Los bloques llegan del hilo de audio; `work_position` devuelve
    la posición de la obra en ese instante (el reloj de reproducción)."""

    def __init__(self, audio_input: AudioInput, work_position: Callable[[], float]) -> None:
        self.audio_input = audio_input
        self._work_position = work_position
        self._lock = threading.Lock()
        self._blocks: list[np.ndarray] = []
        self._offsets: list[float] = []
        self._frames = 0
        self._sample_rate = 0
        self._is_recording = False

    @property
    def is_recording(self) -> bool:
        return self._is_recording

    def start(self) -> None:
        """Abre el micrófono y empieza a juntar. Si no abre, lanza el CodedError de la entrada."""
        with self._lock:
            self._blocks, self._offsets, self._frames = [], [], 0
        self.audio_input.subscribe(self._on_block)
        self._is_recording = True

    def stop(self) -> CapturedTake:
        """Cierra el micrófono y entrega lo captado."""
        self._is_recording = False
        self.audio_input.unsubscribe(self._on_block)
        with self._lock:
            samples = np.concatenate(self._blocks) if self._blocks else np.zeros(0, dtype=np.float32)
            capture = CapturedTake(samples, self._sample_rate, estimate_start_seconds(self._offsets))
            self._blocks, self._offsets = [], []
        return capture

    def _on_block(self, block: np.ndarray, sample_rate: int) -> None:
        position = self._work_position()
        with self._lock:
            self._blocks.append(block.copy())
            self._frames += len(block)
            self._sample_rate = sample_rate
            self._offsets.append(position - self._frames / sample_rate)
