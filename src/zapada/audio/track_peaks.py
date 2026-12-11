"""Picos de la onda de cada pista separada, para la vista multipista (docs/formats.md, analysis/peaks/<pista>.npz).

Se calculan leyendo el audio en bloques (nunca la pista entera en memoria) y se guardan en la obra como caché; valen
mientras el archivo de la pista no cambie de tamaño ni de fecha."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.files import atomic_destination
from zapada.transcription.track_notes import UNIT_SEPARATOR
from zapada.works.work import WorkPaths

logger = logging.getLogger(__name__)

PEAKS_VERSION = 1
PEAKS_PER_SECOND = 200
PEAKS_FOLDER = "peaks"
PEAK_SCALE = 255
# Segundos de audio por bloque de lectura: múltiplo exacto de los tramos, así ningún tramo queda partido entre bloques.
BLOCK_SECONDS = 10


@dataclass(frozen=True)
class TrackPeaks:
    """Un pico por tramo (0 a 1, relativo al pico de la pista) y el pico de la pista en escala lineal."""

    peaks: np.ndarray
    peaks_per_second: int
    peak_level: float

    @property
    def duration(self) -> float:
        return len(self.peaks) / self.peaks_per_second


def level_at(peaks: TrackPeaks, seconds: float, window_seconds: float) -> float:
    """Nivel lineal de la pista en el cabezal: el mayor pico de los tramos de [seconds, seconds + window_seconds),
    ya en escala de la pista (los picos guardados son relativos a su pico). Fuera de la pista vale 0."""
    first = int(seconds * peaks.peaks_per_second)
    last = max(first + 1, int((seconds + window_seconds) * peaks.peaks_per_second))
    if first < 0 or first >= len(peaks.peaks):
        return 0.0
    return float(peaks.peaks[first:last].max()) * peaks.peak_level


def peaks_file(paths: WorkPaths, track: str) -> Path:
    return paths.analysis_dir / PEAKS_FOLDER / f"{track.replace(UNIT_SEPARATOR, '-')}.npz"


def source_stamp(paths: WorkPaths, audio_file: Path) -> dict:
    """The audio file a cache was computed from (relative to Transcripcion/), its size and its modification time: the
    cache is valid while the three match."""
    status = audio_file.stat()
    return {"source": audio_file.relative_to(paths.transcription_dir).as_posix(), "source_size": status.st_size,
            "source_mtime_ns": status.st_mtime_ns}


def compute_peaks(audio_file: Path) -> TrackPeaks:
    """Lee la pista en bloques y devuelve el pico absoluto de cada tramo (el mayor de los canales)."""
    import soundfile

    with soundfile.SoundFile(str(audio_file)) as sound:
        rate = sound.samplerate
        block_frames = rate * BLOCK_SECONDS
        edges = (np.arange(PEAKS_PER_SECOND * BLOCK_SECONDS) * rate) // PEAKS_PER_SECOND
        chunks = []
        for block in sound.blocks(blocksize=block_frames, dtype="float32", always_2d=True):
            loudest = np.abs(block).max(axis=1)
            chunks.append(np.maximum.reduceat(loudest, edges[edges < len(loudest)]))
    result = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    peak_level = float(result.max()) if len(result) else 0.0
    relative = result / peak_level if peak_level > 0 else result
    return TrackPeaks(relative, PEAKS_PER_SECOND, peak_level)


def write_peaks(path: Path, peaks: TrackPeaks, stamp: dict) -> None:
    """Escritura atómica: un temporal junto al archivo y un rename."""
    header = {"version": PEAKS_VERSION, "peaks_per_second": peaks.peaks_per_second,
              "peak_level": round(peaks.peak_level, 6), **stamp}
    scaled = np.round(np.clip(peaks.peaks, 0.0, 1.0) * PEAK_SCALE).astype(np.uint8)
    with atomic_destination(path) as temporary:
        np.savez(temporary, peaks=scaled, header=np.array(json.dumps(header)))


def read_valid_peaks(path: Path, stamp: dict) -> TrackPeaks | None:
    """Los picos guardados si siguen valiendo para ese audio; None si no hay, son de otra versión o el audio cambió.
    Un archivo roto se registra y cuenta como faltante (es una caché: se recalcula)."""
    if not path.is_file():
        return None
    try:
        with np.load(path, allow_pickle=False) as archive:
            header = json.loads(str(archive["header"]))
            stored = archive["peaks"]
    except (OSError, ValueError, KeyError) as error:
        logger.warning("Picos ilegibles en %s, se recalculan: %s", path, error)
        return None
    if header.get("version") != PEAKS_VERSION or any(header.get(key) != value for key, value in stamp.items()):
        return None
    return TrackPeaks(stored.astype(np.float32) / PEAK_SCALE, int(header["peaks_per_second"]),
                      float(header["peak_level"]))


def load_track_peaks(paths: WorkPaths, track: str, audio_file: Path) -> TrackPeaks:
    """Los picos de la pista: de la caché si valen; si no, los calcula y los guarda. Corre en segundo plano."""
    stamp = source_stamp(paths, audio_file)
    path = peaks_file(paths, track)
    cached = read_valid_peaks(path, stamp)
    if cached is not None:
        return cached
    peaks = compute_peaks(audio_file)
    write_peaks(path, peaks, stamp)
    return peaks
