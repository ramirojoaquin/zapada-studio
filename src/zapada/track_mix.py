"""Mezcla de pistas separadas: lectura de cada pista, suma en el mismo instante y nivel de cada una para los vúmetros.
Las ganancias (volumen, M, S, Yo toco) salen de `mix_state.source_gains`.

Sin Qt. Todas las pistas se leen con el mismo índice de muestra, así que una búsqueda las mueve juntas. El cambio de
ganancia se rampa en unos milisegundos para que un M, un S o un volumen no haga clic."""
from __future__ import annotations

from pathlib import Path

import numpy as np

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


def render_block(sources: dict[str, StemSource], gains: dict[str, float], start_frame: int, frame_count: int,
                 previous_gains: dict[str, float] | None = None, ramp_frames: int = 0,
                 peaks: dict[str, float] | None = None, meter_gains: dict[str, float] | None = None) -> np.ndarray:
    """Suma de las pistas en [start_frame, start_frame + frame_count). Si hay ganancias anteriores, cada pista se
    rampa de la anterior a la nueva en ramp_frames muestras y el resto del bloque queda en la ganancia nueva. Una
    ganancia negativa resta la pista (una unidad curada que se calla dentro de Otros). Con `peaks`, guarda ahí el pico
    de cada pista que se lee, el máximo entre lo que tenía y este bloque, con su ganancia o, si está en `meter_gains`,
    con la ganancia con que se oye (la de una unidad curada, que suena por diferencia)."""
    mix = np.zeros((2, frame_count), dtype=np.float32)
    ramp = np.ones(frame_count, dtype=np.float32)
    if previous_gains is None or ramp_frames <= 0:
        ramp_frames = 0
    for name, source in sources.items():
        target = gains.get(name, 0.0)
        before = previous_gains.get(name, target) if previous_gains is not None else target
        if target == 0.0 and before == 0.0:
            continue
        block = source.read(start_frame, frame_count)
        if before == target or ramp_frames == 0:
            mix += block * target
        else:
            ramp_length = min(ramp_frames, frame_count)
            curve = np.linspace(before, target, ramp_length, dtype=np.float32)
            envelope = np.concatenate([curve, np.full(frame_count - ramp_length, target, dtype=np.float32)])
            mix += block * envelope
        if peaks is not None and frame_count > 0:
            scale = abs(meter_gains[name]) if meter_gains and name in meter_gains else max(abs(before), abs(target))
            peaks[name] = max(peaks.get(name, 0.0), float(np.max(np.abs(block))) * scale)
    return mix


def track_levels(source_peaks: dict[str, float], children_of: dict[str, list[str]]) -> dict[str, float]:
    """Nivel de cada pista para los vúmetros, de 0 a 1: el pico de su archivo, y para una madre que suena por sus
    hijas, el mayor de ellas."""
    levels = {name: min(1.0, peak) for name, peak in source_peaks.items()}
    for parent, children in children_of.items():
        if levels.get(parent, 0.0) == 0.0:
            levels[parent] = max((levels.get(child, 0.0) for child in children), default=0.0)
    return levels
