"""Mezcla de pistas separadas: ganancias efectivas (volumen, M y S), lectura de cada pista y suma en el mismo instante.

Sin Qt. Todas las pistas se leen con el mismo índice de muestra, así que una búsqueda las mueve juntas. El cambio de
ganancia se rampa en unos milisegundos para que un M, un S o un volumen no haga clic."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

from zapada.errors import CodedError

# Rampa de los cambios de ganancia: corta para que el cambio se oiga al instante, larga para no hacer clic.
GAIN_RAMP_SECONDS = 0.01
# Cuadros que cada pista decodifica de una vez. Leer bloques de 512 con un seek por llamada costaba unas 2,3 % de un
# núcleo por pista (medido con 14 pistas); con este búfer la lectura secuencial no vuelve a decodificar.
READ_CHUNK_FRAMES = 16384


@dataclass
class TrackState:
    """Estado de una pista en la mezcla: volumen de 0 a 100 %, silencio (M) y solo (S)."""

    name: str
    volume_percent: int = 100
    is_muted: bool = False
    is_soloed: bool = False

    def gain(self, any_solo: bool) -> float:
        """Ganancia que suena: 0 si está en M, o si hay algún solo y esta pista no es uno de ellos."""
        if self.is_muted or (any_solo and not self.is_soloed):
            return 0.0
        return max(0, min(100, self.volume_percent)) / 100.0


def audible_gains(tracks: list[TrackState]) -> dict[str, float]:
    """Ganancia efectiva de cada pista, con la regla de S: si hay solos, solo suenan ellos."""
    any_solo = any(track.is_soloed for track in tracks)
    return {track.name: track.gain(any_solo) for track in tracks}


class StemSource:
    """Una pista FLAC o WAV leída por bloques. Pasa del final con silencio; la frecuencia debe ser la de la mezcla."""

    def __init__(self, name: str, path: Path, expected_sample_rate: int) -> None:
        import soundfile

        self.name = name
        self.path = path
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
            self._fill_buffer(start_frame)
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


def render_block(sources: dict[str, StemSource], gains: dict[str, float], start_frame: int, frame_count: int,
                 previous_gains: dict[str, float] | None = None, ramp_frames: int = 0) -> np.ndarray:
    """Suma de las pistas en [start_frame, start_frame + frame_count). Si hay ganancias anteriores, cada pista se
    rampa de la anterior a la nueva en ramp_frames muestras y el resto del bloque queda en la ganancia nueva."""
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
    return mix
