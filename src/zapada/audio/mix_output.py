"""Salida de audio del mezclador: un callback que pide al pipeline (la mezcla en vivo o el proxy) los cuadros de cada
bloque. Sin Qt: corre en el proceso del mezclador (zapada.audio.mix_host).

El pipeline lo tocan dos hilos (las órdenes y el callback de audio), así que todo pasa por un candado. Lo que corta el
sonido (un salto, la pausa, cambiar de pipeline) se aplica dentro del callback después de un fundido de salida corto,
así no hace clic; si la salida no está sonando se aplica en el momento.

Dispositivo: la variable de entorno ZAPADA_AUDIO_DEVICE elige la salida. Vacía, la salida por omisión del sistema;
"null", ninguna (un hilo llama al callback al ritmo del reloj y el audio se descarta: lo usan las pruebas, que nunca
mandan sonido a la placa); cualquier otro valor es el nombre de un dispositivo de PortAudio (por ejemplo un sink nulo
propio, "zapada_null_f5a, PulseAudio", para medir sin sonar)."""
from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable

import numpy as np

from zapada.audio.audio_output import NORMAL_SCHEDULING, make_thread_realtime
from zapada.audio.click import ClickTrack
from zapada.errors import CodedError

logger = logging.getLogger(__name__)

AUDIO_DEVICE_ENV = "ZAPADA_AUDIO_DEVICE"
NULL_AUDIO_DEVICE = "null"
OUTPUT_CHANNELS = 2
OUTPUT_LATENCY = "low"
FADE_OUT_SECONDS = 0.005
CALLBACK_THREAD_WAIT_SECONDS = 1.0


class NullStatus:
    output_underflow = False


class NullStream:
    """Salida sin dispositivo: un hilo llama al callback cada bloque, al ritmo del reloj monotónico, y descarta el
    audio. Tiene la misma interfaz que sounddevice.OutputStream en lo que usa MixOutput."""

    is_device = False

    def __init__(self, samplerate: float, channels: int, blocksize: int, callback: Callable, **_options) -> None:
        self.samplerate = samplerate
        self.channels = channels
        self.blocksize = blocksize
        self.latency = 0.0
        self._callback = callback
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="salida-nula-de-la-mezcla", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        period = self.blocksize / self.samplerate
        deadline = time.monotonic()
        buffer = np.zeros((self.blocksize, self.channels), dtype=np.float32)
        while not self._stop.is_set():
            self._callback(buffer, self.blocksize, None, NullStatus())
            deadline += period
            self._stop.wait(max(0.0, deadline - time.monotonic()))

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def close(self) -> None:
        self.stop()


def open_output_stream(**options):
    """El flujo de salida que pide ZAPADA_AUDIO_DEVICE; lanza CodedError si el dispositivo no se puede abrir."""
    device = os.environ.get(AUDIO_DEVICE_ENV, "")
    if device == NULL_AUDIO_DEVICE:
        return NullStream(**options)
    try:
        import sounddevice
    except OSError as error:
        raise CodedError("mix-device-failed", str(error)) from error
    try:
        return sounddevice.OutputStream(device=device or None, **options)
    except (sounddevice.PortAudioError, ValueError) as error:
        raise CodedError("mix-device-failed", str(error)) from error


class MixOutput:
    def __init__(self, pipeline, block_frames: int = 512, stream_factory: Callable | None = None) -> None:
        self._pipeline = pipeline
        self._lock = threading.Lock()
        self._block_frames = block_frames
        self._stream_factory = stream_factory or open_output_stream
        self._stream = None
        self._callback_started = threading.Event()
        self._callback_thread_id = 0
        self._fade_out_frames = max(1, int(FADE_OUT_SECONDS * pipeline.sample_rate))
        self._is_playing = False
        self._is_holding = False
        self._is_fading_out = False
        self._was_sounding = False
        self._pending: list[Callable[[], None]] = []
        # El pipeline que todavía suena mientras se apaga, tras cambiar de pipeline con la salida sonando.
        self._fading_pipeline = None
        self._retired: list = []
        self._gain = 1.0
        self._target_gain = 1.0
        self.click = ClickTrack(pipeline.sample_rate)
        self._is_count_in_done = False
        self._master_peaks = np.zeros(OUTPUT_CHANNELS, dtype=np.float32)
        # Ancla de lo que se oye: (muestra de la obra, instante monotónico en que suena, velocidad). La primera es la
        # del arranque tras el último corte: antes de ese instante todavía no suena nada nuevo.
        self._heard: tuple[float, float, float] | None = None
        self._first_heard: tuple[float, float] | None = None
        self.blocks = 0
        self.underflows = 0
        self.busy_seconds = 0.0
        self.max_busy_seconds = 0.0
        self.latency = 0.0
        self.scheduling = NORMAL_SCHEDULING

    @property
    def pipeline(self):
        return self._pipeline

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    def start(self) -> None:
        """Abre la salida y arranca el callback, con el hilo de audio en tiempo real si el sistema lo permite; lanza
        CodedError si el dispositivo no se puede abrir."""
        # Cada flujo nuevo corre su callback en un hilo nuevo: el id del anterior ya no existe.
        self._callback_thread_id = 0
        self._callback_started.clear()
        try:
            stream = self._stream_factory(
                samplerate=self._pipeline.sample_rate, channels=OUTPUT_CHANNELS, blocksize=self._block_frames,
                dtype="float32", latency=OUTPUT_LATENCY, callback=self._on_audio)
            self.latency = float(getattr(stream, "latency", 0.0) or 0.0)
            stream.start()
        except OSError as error:
            raise CodedError("mix-device-failed", str(error)) from error
        self._stream = stream
        if not getattr(stream, "is_device", True):
            return
        if self._callback_started.wait(CALLBACK_THREAD_WAIT_SECONDS):
            self.scheduling = make_thread_realtime(self._callback_thread_id)
        else:
            logger.warning("El callback de la mezcla no arrancó en %.0f s: sigue con prioridad normal",
                           CALLBACK_THREAD_WAIT_SECONDS)

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
        with self._lock:
            for action in self._pending:
                action()
            self._pending.clear()
            self._retire_fading_pipeline()
            self._is_fading_out = False
            self._was_sounding = False

    def _retire_fading_pipeline(self) -> bool:
        """Con el candado tomado. Devuelve si había uno."""
        if self._fading_pipeline is None:
            return False
        self._retired.append(self._fading_pipeline)
        self._fading_pipeline = None
        return True

    def is_sounding(self) -> bool:
        return self._is_playing and not self._is_holding

    def _interrupt(self, action: Callable[[], None]) -> None:
        """Aplica un cambio que corta lo que suena: con la salida sonando, en el próximo callback tras un fundido."""
        with self._lock:
            if self._stream is not None and self._was_sounding:
                self._is_fading_out = True
                self._pending.append(action)
            else:
                action()

    def seek(self, frame: int, is_holding: bool = False) -> None:
        """Salta; con `is_holding` queda callada en la nueva posición hasta `set_holding(False)` (espera al video)."""
        def apply() -> None:
            self._pipeline.seek(frame)
            self._is_holding = is_holding
            self.click.reset()

        self._interrupt(apply)

    def _resume(self, action: Callable[[], None]) -> None:
        """Aplica un cambio que no corta el sonido; si hay cortes pendientes, después de ellos (el orden de las órdenes
        se respeta: soltar la retención no puede quedar antes del salto que la puso)."""
        with self._lock:
            if self._pending:
                self._pending.append(action)
            else:
                action()

    def set_holding(self, is_holding: bool) -> None:
        if is_holding:
            self._interrupt(lambda: setattr(self, "_is_holding", True))
        else:
            self._resume(lambda: setattr(self, "_is_holding", False))

    def set_playing(self, is_playing: bool) -> None:
        if is_playing:
            self._resume(lambda: setattr(self, "_is_playing", True))
        else:
            self._interrupt(self._stop_playing)

    def _stop_playing(self) -> None:
        self._is_playing = False
        self.click.cancel_count_in()

    def begin_count_in(self, bars: int) -> None:
        """Empieza a sonar con `bars` compases de cuenta previa: el clic marca el pulso de la obra a la velocidad
        actual y, al terminar, la reproducción sigue sola (`take_count_in_done` lo avisa). Sin grilla de pulsos no hay
        cuenta y la reproducción arranca en el acto."""
        def apply() -> None:
            self._is_playing = True
            is_counting = self.click.start_count_in(
                bars, self._pipeline.media_frame() / self._pipeline.sample_rate, self._pipeline.speed)
            self._is_count_in_done = not is_counting

        self._resume(apply)

    def take_count_in_done(self) -> bool:
        """Si terminó (o no hubo) la cuenta previa desde la última consulta."""
        with self._lock:
            is_done, self._is_count_in_done = self._is_count_in_done, False
        return is_done

    def set_pipeline(self, pipeline) -> None:
        """Cambia de pipeline (la mezcla en vivo o el proxy) en el acto: las órdenes que siguen ya van al nuevo. Con la
        salida sonando, el anterior se apaga con el fundido del próximo bloque. Queda retirado hasta
        `collect_retired`, que lo cierra fuera del hilo de audio."""
        with self._lock:
            previous, self._pipeline = self._pipeline, pipeline
            if self._stream is not None and self._was_sounding and self._fading_pipeline is None:
                self._is_fading_out = True
                self._fading_pipeline = previous
            else:
                self._retired.append(previous)

    def collect_retired(self) -> list:
        with self._lock:
            retired, self._retired = self._retired, []
        return retired

    def set_master_gain(self, amplitude: float) -> None:
        """Volumen general (amplitud); el cambio se rampa a lo largo del próximo bloque."""
        with self._lock:
            self._target_gain = max(0.0, float(amplitude))

    def call(self, action: Callable) -> object:
        """Ejecuta una orden sobre el pipeline (ganancias, velocidad, loop) con el candado del callback."""
        with self._lock:
            return action(self._pipeline)

    def take_peaks(self) -> dict[str, float]:
        with self._lock:
            return self._pipeline.take_peaks()

    def take_master_peaks(self) -> tuple[float, float]:
        """Pico de la salida por canal (izquierdo, derecho) desde la última lectura, para el vúmetro general."""
        with self._lock:
            left, right = (float(value) for value in self._master_peaks)
            self._master_peaks[:] = 0.0
        return left, right

    def media_frame(self, monotonic: float | None = None) -> float:
        """Muestra de la obra que se oye en el instante `monotonic`: la del último bloque entregado, corrida por el
        tiempo que falta para que ese bloque suene (lo que informa PortAudio) o el que pasó desde entonces."""
        now = time.monotonic() if monotonic is None else monotonic
        with self._lock:
            if not self._was_sounding or self._heard is None:
                return self._pipeline.media_frame()
            first_frame, first_at = self._first_heard
            if now < first_at:
                return first_frame
            frame, heard_at, speed = self._heard
            return min(float(self._pipeline.total_frames),
                       frame + (now - heard_at) * self._pipeline.sample_rate * speed)

    def _lead_seconds(self, time_info) -> float:
        if time_info is None:
            return self.latency
        lead = time_info.outputBufferDacTime - time_info.currentTime
        return lead if 0.0 < lead < 1.0 else self.latency

    def _on_audio(self, outdata, frame_count, time_info, status) -> None:
        began = time.perf_counter()
        if not self._callback_started.is_set():
            self._callback_thread_id = threading.get_native_id()
            self._callback_started.set()
        if status.output_underflow:
            self.underflows += 1
        heard_at = time.monotonic() + self._lead_seconds(time_info)
        out = np.zeros((OUTPUT_CHANNELS, frame_count), dtype=np.float32)
        with self._lock:
            written = 0
            if self._is_fading_out:
                written = min(self._fade_out_frames, frame_count)
                envelope = np.linspace(self._gain, 0.0, written, dtype=np.float32)
                out[:, :written] = (self._fading_pipeline or self._pipeline).read(written) * envelope
                self._is_fading_out = False
            is_restart = self._retire_fading_pipeline() or bool(self._pending) or not self._was_sounding
            for action in self._pending:
                action()
            self._pending.clear()
            if self._is_playing and not self._is_holding and self.click.is_counting_in():
                written += self.click.render_count_in(out, written)
                self._is_count_in_done = not self.click.is_counting_in()
            if self.is_sounding() and written < frame_count and not self.click.is_counting_in():
                start_at = heard_at + written / self._pipeline.sample_rate
                frame = self._pipeline.media_frame()
                if is_restart:
                    self._first_heard = (frame, start_at)
                self._heard = (frame, start_at, self._pipeline.speed)
                envelope = np.linspace(self._gain, self._target_gain, frame_count - written, dtype=np.float32)
                position = self._pipeline.media_frame() / self._pipeline.sample_rate
                out[:, written:] = self._pipeline.read(frame_count - written) * envelope
                self._gain = self._target_gain
                self._was_sounding = True
                self.click.render(out, position, self._pipeline.speed, written)
                np.maximum(self._master_peaks, np.abs(out).max(axis=1), out=self._master_peaks)
            else:
                self._was_sounding = False
        outdata[:] = out.T
        self.blocks += 1
        busy = time.perf_counter() - began
        self.busy_seconds += busy
        self.max_busy_seconds = max(self.max_busy_seconds, busy)
