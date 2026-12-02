"""Pipeline del mezclador: suma las pistas en la posición de entrada y la pasa por UNA instancia de Rubber Band R3.

Sin Qt ni dispositivo: `read` devuelve bloques estéreo float32 y la salida de audio (app/mix_output.py) los pide desde
su callback. La posición de medio se deriva de las muestras entregadas; la búsqueda reinicia el estirador y hace un
fundido corto para que no quede un clic."""
from __future__ import annotations

import numpy as np

from zapada.rubberband import RealtimeStretcher
from zapada.track_mix import GAIN_RAMP_SECONDS, StemSource, render_block

MIN_SPEED = 0.25
MAX_SPEED = 1.5
MIN_PITCH_SEMITONES = -12
MAX_PITCH_SEMITONES = 12
SEEK_FADE_SECONDS = 0.005
INPUT_BLOCK_FRAMES = 1024


def clamp_speed(speed: float) -> float:
    return max(MIN_SPEED, min(MAX_SPEED, speed))


def pitch_scale(semitones: int) -> float:
    return 2.0 ** (semitones / 12.0)


class MixPipeline:
    """Mezcla y estira de forma continua; el tiempo de medio sale de las muestras que se entregaron."""

    def __init__(self, sources: dict[str, StemSource], sample_rate: int, total_frames: int,
                 speed: float = 1.0, pitch_semitones: int = 0) -> None:
        self.sources = sources
        self.sample_rate = sample_rate
        self.total_frames = total_frames
        self.speed = clamp_speed(speed)
        self.pitch_semitones = pitch_semitones
        self.gains: dict[str, float] = {name: 1.0 for name in sources}
        self._previous_gains: dict[str, float] | None = None
        self._ramp_frames = max(1, int(GAIN_RAMP_SECONDS * sample_rate))
        self._input_frame = 0
        self._origin_frame = 0
        self._delivered_frames = 0
        self._fade_frames_left = 0
        self._stretcher = RealtimeStretcher(sample_rate, 2, 1.0 / self.speed, pitch_scale(pitch_semitones),
                                            block_frames=INPUT_BLOCK_FRAMES)

    def close(self) -> None:
        self._stretcher.close()
        for source in self.sources.values():
            source.close()

    def set_gains(self, gains: dict[str, float]) -> None:
        """Ganancias efectivas de cada pista (de track_mix.audible_gains). Se rampan en el próximo bloque."""
        self._previous_gains = dict(self.gains)
        self.gains = {name: float(gains.get(name, 0.0)) for name in self.sources}

    def set_speed(self, speed: float) -> None:
        self.speed = clamp_speed(speed)
        self._stretcher.set_time_ratio(1.0 / self.speed)

    def set_pitch(self, semitones: int) -> None:
        self.pitch_semitones = semitones
        self._stretcher.set_pitch_scale(pitch_scale(semitones))

    def seek(self, frame: int) -> None:
        """Búsqueda: todas las pistas saltan a la misma muestra y el estirador se reinicia (sin resto del tramo viejo)."""
        self._input_frame = max(0, min(frame, self.total_frames))
        self._origin_frame = self._input_frame
        self._stretcher.reset()
        self._delivered_frames = 0
        self._fade_frames_left = max(1, int(SEEK_FADE_SECONDS * self.sample_rate))

    def media_frame(self) -> float:
        """Muestra de la mezcla que suena ahora: el origen de la última búsqueda más lo entregado (traducido con la
        velocidad) menos la latencia del estirador."""
        latency = self._stretcher.latency_frames()
        played = max(0, self._delivered_frames - latency)
        return min(float(self.total_frames), self._origin_frame + played * self.speed)

    def read(self, frame_count: int) -> np.ndarray:
        """Próximos `frame_count` cuadros estéreo (2, n) float32; al final de la obra, silencio."""
        while self._stretcher.available_frames() < frame_count:
            if self._input_frame >= self.total_frames:
                break
            need = min(max(self._stretcher.samples_required(), 1), INPUT_BLOCK_FRAMES, self.total_frames - self._input_frame)
            block = render_block(self.sources, self.gains, self._input_frame, need,
                                 previous_gains=self._previous_gains, ramp_frames=self._ramp_frames)
            self._previous_gains = None
            self._stretcher.feed(block)
            self._input_frame += need
        available = min(frame_count, self._stretcher.available_frames())
        out = np.zeros((2, frame_count), dtype=np.float32)
        if available:
            out[:, :available] = self._stretcher.retrieve(available)
        self._delivered_frames += available
        if self._fade_frames_left > 0:
            fade = min(self._fade_frames_left, frame_count)
            out[:, :fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            self._fade_frames_left -= fade
        return out
