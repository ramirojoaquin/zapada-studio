"""Pipeline del mezclador: suma las pistas en la posición de entrada y la pasa por UNA etapa de tempo y altura.

En el modo independiente la etapa es una instancia de Rubber Band R3 (velocidad y transposición por separado); en el
acoplado es un remuestreo con soxr (la velocidad arrastra la altura, como en un tocadiscos), sin ningún R3. Sin Qt ni
dispositivo: `read` devuelve bloques estéreo float32 y la salida de audio (audio/mix_output.py) los pide desde su
callback.

La posición de medio (la muestra de la obra que corresponde al próximo cuadro que se entrega) sale de un ancla: la
posición al último salto o cambio de velocidad más lo entregado desde entonces por la velocidad. Al saltar se reinicia
la etapa y se descarta su retardo de arranque, así la salida queda alineada con la muestra pedida. El loop A-B se
resuelve en la entrada (la etapa no se reinicia al volver a A, así el loop no corta) y en la posición de medio."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from zapada.audio.equalizer import EqChain, EqualizerBank
from zapada.audio.mix_state import base_term
from zapada.audio.rubberband import RealtimeStretcher
from zapada.audio.track_mix import GAIN_RAMP_SECONDS, StemSource, render_block

MIN_SPEED = 0.25
MAX_SPEED = 2.0
SEEK_FADE_SECONDS = 0.005
INPUT_BLOCK_FRAMES = 1024
CHANNELS = 2
RESAMPLE_QUALITY = "VHQ"


def clamp_speed(speed: float) -> float:
    return max(MIN_SPEED, min(MAX_SPEED, speed))


def pitch_scale(semitones: float) -> float:
    return 2.0 ** (semitones / 12.0)


def mix_speed(user_speed: float, pitch_semitones: float, is_coupled: bool) -> float:
    """Velocidad real de la mezcla: la del usuario, o la que sale de la transposición en el modo acoplado."""
    return pitch_scale(pitch_semitones) if is_coupled else clamp_speed(user_speed)


def apply_fade_in(block: np.ndarray, frames_left: int, fade_frames: int) -> int:
    """Rampa de entrada tras un salto: aplica lo que queda de la rampa al bloque y devuelve lo que sigue quedando."""
    if frames_left <= 0:
        return 0
    count = min(frames_left, block.shape[1])
    done = fade_frames - frames_left
    block[:, :count] *= (np.arange(done, done + count, dtype=np.float32) / fade_frames)
    return frames_left - count


class StretchStage:
    """Rubber Band R3 en tiempo real con las opciones del modo independiente."""

    def __init__(self, sample_rate: int, speed: float, pitch_semitones: float) -> None:
        self._stretcher = RealtimeStretcher(sample_rate, CHANNELS, 1.0 / speed, pitch_scale(pitch_semitones),
                                            block_frames=INPUT_BLOCK_FRAMES)
        self._discard_frames = 0
        self.restart()

    def restart(self) -> None:
        """Arranque limpio: el silencio de entrada que recomienda la biblioteca y el descarte de su retardo."""
        self._stretcher.reset()
        pad = self._stretcher.preferred_start_pad_frames()
        while pad > 0:
            count = min(pad, INPUT_BLOCK_FRAMES)
            self._stretcher.feed(np.zeros((CHANNELS, count), dtype=np.float32))
            pad -= count
        self._discard_frames = self._stretcher.start_delay_frames()

    def set_audio(self, speed: float, pitch_semitones: float) -> None:
        self._stretcher.set_time_ratio(1.0 / speed)
        self._stretcher.set_pitch_scale(pitch_scale(pitch_semitones))

    def wanted_input(self) -> int:
        return max(1, min(self._stretcher.samples_required(), INPUT_BLOCK_FRAMES))

    def feed(self, block: np.ndarray, is_final: bool = False) -> None:
        self._stretcher.feed(block, is_final=is_final)

    def available(self) -> int:
        while self._discard_frames > 0:
            ready = self._stretcher.available_frames()
            if ready == 0:
                return 0
            dropped = self._stretcher.retrieve(min(ready, self._discard_frames, self._stretcher.block_frames))
            self._discard_frames -= dropped.shape[1]
        return self._stretcher.available_frames()

    def take(self, frames: int) -> np.ndarray:
        chunks = []
        while frames > 0:
            chunk = self._stretcher.retrieve(min(frames, self._stretcher.block_frames))
            if chunk.shape[1] == 0:
                break
            chunks.append(chunk)
            frames -= chunk.shape[1]
        return np.concatenate(chunks, axis=1) if chunks else np.zeros((CHANNELS, 0), dtype=np.float32)

    def close(self) -> None:
        self._stretcher.close()


class ResampleStage:
    """Modo acoplado: remuestreo con soxr de calidad muy alta; sin estirar, la altura sigue a la velocidad."""

    def __init__(self, sample_rate: int, speed: float) -> None:
        self._sample_rate = sample_rate
        self._speed = speed
        self._stream = None
        self._pending = np.zeros((CHANNELS, 0), dtype=np.float32)
        self.restart()

    def restart(self) -> None:
        import soxr

        self._stream = soxr.ResampleStream(self._sample_rate * self._speed, self._sample_rate, CHANNELS,
                                           dtype="float32", quality=RESAMPLE_QUALITY)
        self._pending = np.zeros((CHANNELS, 0), dtype=np.float32)

    def wanted_input(self) -> int:
        return INPUT_BLOCK_FRAMES

    def feed(self, block: np.ndarray, is_final: bool = False) -> None:
        resampled = self._stream.resample_chunk(np.ascontiguousarray(block.T), last=is_final)
        if len(resampled):
            self._pending = np.concatenate([self._pending, resampled.T], axis=1)

    def available(self) -> int:
        return self._pending.shape[1]

    def take(self, frames: int) -> np.ndarray:
        out, self._pending = self._pending[:, :frames], self._pending[:, frames:]
        return out

    def close(self) -> None:
        self._stream = None


class MixPipeline:
    """Mezcla y estira de forma continua; el tiempo de medio sale de las muestras que se entregaron."""

    def __init__(self, sources: dict[str, StemSource], sample_rate: int, total_frames: int,
                 speed: float = 1.0, pitch_semitones: float = 0, is_coupled: bool = False,
                 gains: dict[str, float] | None = None, meter_gains: dict[str, float] | None = None,
                 pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> None:
        self.sources = sources
        self.sample_rate = sample_rate
        self.total_frames = total_frames
        self.user_speed = clamp_speed(speed)
        self.pitch_semitones = pitch_semitones
        self.is_coupled = is_coupled
        # Las ganancias iniciales valen desde la primera muestra, sin rampa.
        self.gains = {name: 1.0 if gains is None and name in sources else float((gains or {}).get(name, 0.0))
                      for name in self._term_names(sources, gains)}
        self.meter_gains = dict(meter_gains or {})
        self.pans = {name: float((pans or {}).get(name, 0.0)) for name in self._term_names(sources, gains)}
        self.equalizers = EqualizerBank(sample_rate)
        self.equalizers.set_chains(eqs)
        self._previous_gains: dict[str, float] | None = None
        self._previous_pans: dict[str, float] | None = None
        self._ramp_frames = max(1, int(GAIN_RAMP_SECONDS * sample_rate))
        self._fade_frames = max(1, int(SEEK_FADE_SECONDS * sample_rate))
        self._peaks: dict[str, tuple[float, float]] = {}
        self._loop: tuple[int, int] | None = None
        self._is_loop_armed = False
        self._input_frame = 0
        self._is_flushed = False
        self._anchor_media = 0.0
        self._anchor_output = 0
        self._delivered_frames = 0
        self._fade_frames_left = 0
        self._stage = self._build_stage()

    @property
    def speed(self) -> float:
        """Velocidad real de la mezcla: la del usuario, o la que sale de la transposición en el modo acoplado."""
        return mix_speed(self.user_speed, self.pitch_semitones, self.is_coupled)

    def _build_stage(self) -> StretchStage | ResampleStage:
        if self.is_coupled:
            return ResampleStage(self.sample_rate, self.speed)
        return StretchStage(self.sample_rate, self.speed, self.pitch_semitones)

    def close(self) -> None:
        self._stage.close()
        for source in self.sources.values():
            source.close()

    @staticmethod
    def _term_names(sources: dict[str, StemSource], gains: dict[str, float] | None) -> list[str]:
        """Las fuentes y, solo si la mezcla las trae, sus términos de base (`base_term`)."""
        return [*sources, *(base_term(name) for name in sources if gains is not None and base_term(name) in gains)]

    def set_gains(self, gains: dict[str, float], meter_gains: dict[str, float] | None = None,
                  pans: dict[str, float] | None = None, eqs: dict[str, EqChain] | None = None) -> None:
        """Ganancias efectivas de cada pista (de mix_state.source_gains), para los vúmetros de las unidades curadas la
        ganancia con que se oyen (mix_state.meter_gains), el panorama (mix_state.source_pans) y el ecualizador
        (mix_state.source_eqs) de cada pista. Se rampan en el próximo bloque."""
        self._previous_gains = dict(self.gains)
        self._previous_pans = dict(self.pans)
        self.gains = {name: float(gains.get(name, 0.0)) for name in self._term_names(self.sources, gains)}
        self.pans = {name: float((pans or {}).get(name, 0.0)) for name in self._term_names(self.sources, gains)}
        self.meter_gains = dict(meter_gains or {})
        self.equalizers.set_chains(eqs, is_ramped=True)

    def set_audio(self, speed: float, pitch_semitones: float, is_coupled: bool) -> None:
        """Velocidad, transposición y modo. En el independiente el R3 cambia en vivo; pasar de un modo al otro, o
        cambiar la velocidad del acoplado, rehace la etapa desde la posición actual (con la rampa de entrada)."""
        position = self.media_frame()
        is_rebuilt = is_coupled != self.is_coupled or (is_coupled and pitch_semitones != self.pitch_semitones)
        self.user_speed = clamp_speed(speed)
        self.pitch_semitones = pitch_semitones
        self.is_coupled = is_coupled
        if is_rebuilt:
            self._stage.close()
            self._stage = self._build_stage()
            self.seek(round(position))
            return
        self._stage.set_audio(self.speed, pitch_semitones)
        self._reanchor(position)

    def set_speed(self, speed: float) -> None:
        self.set_audio(speed, self.pitch_semitones, self.is_coupled)

    def set_loop(self, start_frame: int | None, end_frame: int | None) -> None:
        """Loop A-B en muestras de la obra (None lo quita). Como en mpv, vuelve a A solo si la reproducción está antes
        de B; si la entrada ya pasó B (lo que está dentro del estirador), vuelve a A desde ya."""
        position = self.media_frame()
        bounds = None
        if start_frame is not None and end_frame is not None:
            bounds = (max(0, start_frame), min(end_frame, self.total_frames))
        self._loop = bounds if bounds is not None and bounds[1] > bounds[0] else None
        self._reanchor(position)
        self._arm_loop(position)
        if self._is_loop_armed and self._input_frame >= self._loop[1]:
            self._input_frame = self._loop[0]

    def _arm_loop(self, position: float) -> None:
        self._is_loop_armed = self._loop is not None and position < self._loop[1]

    def _reanchor(self, position: float) -> None:
        self._anchor_media = position
        self._anchor_output = self._delivered_frames

    def seek(self, frame: int) -> None:
        """Búsqueda: todas las pistas saltan a la misma muestra y la etapa arranca de nuevo (sin resto del tramo
        viejo)."""
        self._input_frame = max(0, min(frame, self.total_frames))
        self._delivered_frames = 0
        self._reanchor(float(self._input_frame))
        self._arm_loop(float(self._input_frame))
        self._stage.restart()
        self._is_flushed = False
        self._fade_frames_left = self._fade_frames

    def media_frame(self) -> float:
        """Muestra de la obra que corresponde al próximo cuadro que se entrega."""
        position = self._anchor_media + (self._delivered_frames - self._anchor_output) * self.speed
        if self._is_loop_armed and position >= self._loop[1]:
            start, end = self._loop
            position = start + (position - start) % (end - start)
        return min(float(self.total_frames), position)

    def take_peaks(self) -> dict[str, tuple[float, float]]:
        """Pico de cada pista, por canal (izquierdo, derecho), desde la última lectura (para los vúmetros)."""
        peaks, self._peaks = self._peaks, {}
        return peaks

    def _feed_next_block(self) -> None:
        end = self._loop[1] if self._is_loop_armed else self.total_frames
        count = min(self._stage.wanted_input(), end - self._input_frame)
        block = render_block(self.sources, self.gains, self._input_frame, count,
                             previous_gains=self._previous_gains, ramp_frames=self._ramp_frames, peaks=self._peaks,
                             meter_gains=self.meter_gains, pans=self.pans, previous_pans=self._previous_pans,
                             equalizers=self.equalizers)
        self._previous_gains = None
        self._previous_pans = None
        self._stage.feed(block)
        self._input_frame += count
        if self._is_loop_armed and self._input_frame >= self._loop[1]:
            self._input_frame = self._loop[0]

    def read(self, frame_count: int) -> np.ndarray:
        """Próximos `frame_count` cuadros estéreo (2, n) float32; al final de la obra, silencio."""
        while self._stage.available() < frame_count and not self._is_flushed:
            if self._input_frame >= self.total_frames:
                self._stage.feed(np.zeros((CHANNELS, 0), dtype=np.float32), is_final=True)
                self._is_flushed = True
                break
            self._feed_next_block()
        available = min(frame_count, self._stage.available())
        out = np.zeros((CHANNELS, frame_count), dtype=np.float32)
        if available:
            out[:, :available] = self._stage.take(available)
        self._delivered_frames += available
        self._fade_frames_left = apply_fade_in(out, self._fade_frames_left, self._fade_frames)
        return out

    def is_finished(self) -> bool:
        """Ya salió todo: la entrada llegó al final y la etapa no tiene nada más."""
        return self._is_flushed and self._stage.available() == 0


class ProxyPipeline:
    """Reproduce el proxy de Optimizar: la mezcla ya estirada a `proxy_speed`, así que el costo es leer un archivo. El
    cuadro p del proxy es la muestra p * proxy_speed de la obra; el loop A-B se resuelve en esa escala."""

    def __init__(self, path: Path, sample_rate: int, total_frames: int, proxy_speed: float) -> None:
        self._source = StemSource("proxy", path, sample_rate)
        self.sample_rate = sample_rate
        self.total_frames = total_frames
        self.speed = proxy_speed
        self._frame = 0
        self._loop: tuple[int, int] | None = None
        self._is_loop_armed = False
        self._fade_frames = max(1, int(SEEK_FADE_SECONDS * sample_rate))
        self._fade_frames_left = 0

    def close(self) -> None:
        self._source.close()

    def media_frame(self) -> float:
        return min(float(self.total_frames), self._frame * self.speed)

    def seek(self, frame: int) -> None:
        self._frame = max(0, min(round(frame / self.speed), self._source.frames))
        self._is_loop_armed = self._loop is not None and self._frame < self._loop[1]
        self._fade_frames_left = self._fade_frames

    def set_loop(self, start_frame: int | None, end_frame: int | None) -> None:
        bounds = None
        if start_frame is not None and end_frame is not None:
            bounds = (round(start_frame / self.speed), round(min(end_frame, self.total_frames) / self.speed))
        self._loop = bounds if bounds is not None and bounds[1] > bounds[0] else None
        self._is_loop_armed = self._loop is not None and self._frame < self._loop[1]

    def take_peaks(self) -> dict[str, tuple[float, float]]:
        return {}

    def read(self, frame_count: int) -> np.ndarray:
        out = np.zeros((CHANNELS, frame_count), dtype=np.float32)
        done = 0
        while done < frame_count:
            end = self._loop[1] if self._is_loop_armed else self._source.frames
            count = min(frame_count - done, end - self._frame)
            if count <= 0:
                if not self._is_loop_armed:
                    break
                self._frame = self._loop[0]
                continue
            out[:, done:done + count] = self._source.read(self._frame, count)
            self._frame += count
            done += count
        self._fade_frames_left = apply_fade_in(out, self._fade_frames_left, self._fade_frames)
        return out
