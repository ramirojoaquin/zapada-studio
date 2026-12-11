"""Mezcla de pistas separadas: lectura de cada pista, suma en el mismo instante y nivel de cada una para los vúmetros.
Las ganancias (volumen, M, S, Yo toco) salen de `mix_state.source_gains`.

Sin Qt. Todas las pistas se leen con el mismo índice de muestra, así que una búsqueda las mueve juntas. El cambio de
ganancia se rampa en unos milisegundos para que un M, un S o un volumen no haga clic."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from zapada.audio.equalizer import EqualizerBank
from zapada.audio.mix_state import base_term
from zapada.errors import CodedError

# Rampa de los cambios de ganancia: corta para que el cambio se oiga al instante, larga para no hacer clic.
GAIN_RAMP_SECONDS = 0.01
# Cuadros que cada pista decodifica de una vez. Leer bloques de 512 con un seek por llamada costaba unas 2,3 % de un
# núcleo por pista (medido con 14 pistas); con este búfer la lectura secuencial no vuelve a decodificar.
READ_CHUNK_FRAMES = 16384


class StemSource:
    """Una pista FLAC o WAV leída por bloques. Pasa del final con silencio; la frecuencia debe ser la de la mezcla.

    `stagger_frames` acorta el primer bloque tras un salto: con un desfase distinto por pista, cada una decodifica su
    bloque siguiente en un callback distinto en lugar de todas en el mismo."""

    def __init__(self, name: str, path: Path, expected_sample_rate: int, stagger_frames: int = 0) -> None:
        import soundfile

        self.name = name
        self.path = path
        self._stagger_frames = stagger_frames
        try:
            self._file = soundfile.SoundFile(str(path), mode="r")
        except (OSError, RuntimeError) as error:
            raise CodedError("mix-stem-unreadable", str(error), path=str(path)) from error
        if self._file.samplerate != expected_sample_rate:
            raise CodedError("mix-stem-rate", f"{self._file.samplerate} Hz", path=str(path))
        self.channels = self._file.channels
        self.frames = self._file.frames
        self._buffer: np.ndarray | None = None
        self._buffer_start = 0
        self._buffer_end = 0

    def read(self, start_frame: int, frame_count: int) -> np.ndarray:
        """Bloque (2, n) float32 desde start_frame; si la pista es mono, lo duplica a estéreo. Lo que cae fuera
        del archivo sale en silencio."""
        out = np.zeros((2, frame_count), dtype=np.float32)
        if start_frame < 0 or start_frame >= self.frames or frame_count <= 0:
            return out
        end_frame = min(start_frame + frame_count, self.frames)
        if not self._is_buffered(start_frame, end_frame):
            is_sequential = self._buffer is not None and self._buffer_start <= start_frame <= self._buffer_end
            self._fill_buffer(start_frame, READ_CHUNK_FRAMES - (0 if is_sequential else self._stagger_frames))
        if not self._is_buffered(start_frame, end_frame):
            self._fill_buffer(start_frame, length=end_frame - start_frame)
        first = start_frame - self._buffer_start
        out[:, :end_frame - start_frame] = self._buffer[:, first:first + (end_frame - start_frame)]
        return out

    def _is_buffered(self, start_frame: int, end_frame: int) -> bool:
        return self._buffer is not None and self._buffer_start <= start_frame and end_frame <= self._buffer_end

    def _fill_buffer(self, start_frame: int, length: int = READ_CHUNK_FRAMES) -> None:
        length = min(length, self.frames - start_frame)
        self._file.seek(start_frame)
        block = self._file.read(length, dtype="float32", always_2d=True).T
        if self.channels == 1:
            block = np.vstack([block[0], block[0]])
        self._buffer = np.ascontiguousarray(block[:2])
        self._buffer_start = start_frame
        self._buffer_end = start_frame + self._buffer.shape[1]

    def close(self) -> None:
        self._file.close()


def open_sources(stem_paths: dict[str, str], sample_rate: int) -> dict[str, StemSource]:
    """Abre todas las pistas o ninguna: si una falla, cierra las que ya abrió y propaga el error."""
    sources: dict[str, StemSource] = {}
    try:
        for index, (name, path) in enumerate(stem_paths.items()):
            stagger = index * READ_CHUNK_FRAMES // (2 * len(stem_paths))
            sources[name] = StemSource(name, Path(path), sample_rate, stagger)
    except CodedError:
        for source in sources.values():
            source.close()
        raise
    return sources


def pan_gains(pan: float, is_mono: bool) -> tuple[float, float]:
    """Ganancia de (izquierda, derecha) de una pista con panorama `pan` de -1 (izquierda) a 1 (derecha).

    Pista mono: ley de potencia constante (L = raíz de 2 por coseno, R = raíz de 2 por seno, con ángulo de 0 a 90
    grados); la potencia L al cuadrado más R al cuadrado vale 2 en todo el recorrido, y en el centro ambos canales
    valen 1, así que un panorama en 0 no cambia la mezcla. Pista estéreo: balance, el canal del lado contrario baja
    con el coseno y el del mismo lado queda en 1."""
    pan = max(-1.0, min(1.0, pan))
    if is_mono:
        angle = (pan + 1.0) * math.pi / 4.0
        return math.sqrt(2.0) * math.cos(angle), math.sqrt(2.0) * math.sin(angle)
    reduction = math.cos(abs(pan) * math.pi / 2.0)
    return (1.0, reduction) if pan < 0.0 else (reduction, 1.0)


def _terms(sources: dict[str, StemSource]) -> list[tuple[str, StemSource, bool]]:
    """Los términos de la mezcla: cada fuente y, aparte, el que resta la base de una fuente curada (`base_term`)."""
    return [term for name, source in sources.items()
            for term in ((name, source, False), (base_term(name), source, True))]


def render_block(sources: dict[str, StemSource], gains: dict[str, float], start_frame: int, frame_count: int,
                 previous_gains: dict[str, float] | None = None, ramp_frames: int = 0,
                 peaks: dict[str, tuple[float, float]] | None = None, meter_gains: dict[str, float] | None = None,
                 pans: dict[str, float] | None = None, previous_pans: dict[str, float] | None = None,
                 equalizers: EqualizerBank | None = None) -> np.ndarray:
    """Suma de las pistas en [start_frame, start_frame + frame_count). Si hay ganancias o panoramas anteriores, cada
    canal de cada pista se rampa del valor anterior al nuevo en ramp_frames muestras y el resto del bloque queda en el
    nuevo. Una ganancia negativa resta la pista (una unidad curada que se calla dentro de Otros). `pans` es el
    panorama de cada pista (`pan_gains`); sin él, o en 0, la pista suena centrada. Con `peaks`, guarda ahí el pico de
    cada canal (izquierdo, derecho) de cada pista que se lee, el máximo entre lo que tenía y este bloque, ya con
    su ganancia y su panorama o, si está en `meter_gains`, con la ganancia con que se oye (la de una unidad curada,
    que suena por diferencia). Con `equalizers`, cada pista se ecualiza apenas se lee (antes de los picos, la ganancia y
    el panorama), con el mismo código en la mezcla en vivo, el proxy y la exportación."""
    mix = np.zeros((2, frame_count), dtype=np.float32)
    # One work buffer for the whole block, whatever the number of tracks: each track is scaled into it and added.
    scaled = np.empty((2, frame_count), dtype=np.float32)
    envelope: np.ndarray | None = None
    if (previous_gains is None and previous_pans is None) or ramp_frames <= 0:
        ramp_frames = 0
    for name, source, is_base_term in _terms(sources):
        target = gains.get(name, 0.0)
        before = previous_gains.get(name, target) if previous_gains is not None else target
        if target == 0.0 and before == 0.0:
            continue
        pan_target = pans.get(name, 0.0) if pans is not None else 0.0
        pan_before = previous_pans.get(name, pan_target) if previous_pans is not None else pan_target
        is_mono = source.channels == 1
        left_target, right_target = pan_gains(pan_target, is_mono)
        left_before, right_before = pan_gains(pan_before, is_mono)
        block = source.read(start_frame, frame_count)
        if equalizers is not None:
            block = equalizers.process(name, block, start_frame, ramp_frames)
        if (before == target and pan_before == pan_target) or ramp_frames == 0:
            np.multiply(block[0], target * left_target, out=scaled[0])
            np.multiply(block[1], target * right_target, out=scaled[1])
        else:
            if envelope is None:
                envelope = np.empty((2, frame_count), dtype=np.float32)
            ramp_length = min(ramp_frames, frame_count)
            envelope[0, :ramp_length] = np.linspace(before * left_before, target * left_target, ramp_length)
            envelope[1, :ramp_length] = np.linspace(before * right_before, target * right_target, ramp_length)
            envelope[0, ramp_length:] = target * left_target
            envelope[1, ramp_length:] = target * right_target
            np.multiply(block, envelope, out=scaled)
        mix += scaled
        if peaks is not None and frame_count > 0 and not is_base_term:
            if meter_gains and name in meter_gains:
                scale_left = scale_right = abs(meter_gains[name])
                scale_left *= left_target
                scale_right *= right_target
            else:
                scale_left = max(abs(before * left_before), abs(target * left_target))
                scale_right = max(abs(before * right_before), abs(target * right_target))
            peak_left, peak_right = np.abs(block).max(axis=1)
            old_left, old_right = peaks.get(name, (0.0, 0.0))
            peaks[name] = (max(old_left, float(peak_left) * scale_left),
                           max(old_right, float(peak_right) * scale_right))
    return mix


def track_levels(source_peaks: dict[str, tuple[float, float]],
                 children_of: dict[str, list[str]]) -> dict[str, tuple[float, float]]:
    """Nivel de cada pista para los vúmetros, de 0 a 1 por canal (izquierdo, derecho): el pico de su archivo, y para
    una madre que suena por sus hijas, el mayor de ellas en cada canal."""
    levels = {name: (min(1.0, left), min(1.0, right)) for name, (left, right) in source_peaks.items()}
    for parent, children in children_of.items():
        if levels.get(parent, (0.0, 0.0)) == (0.0, 0.0):
            levels[parent] = (max((levels.get(child, (0.0, 0.0))[0] for child in children), default=0.0),
                              max((levels.get(child, (0.0, 0.0))[1] for child in children), default=0.0))
    return levels
