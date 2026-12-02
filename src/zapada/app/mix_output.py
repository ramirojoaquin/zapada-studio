"""Salida de audio del mezclador: un callback de sounddevice que pide al MixPipeline los cuadros de cada bloque.

El pipeline lo tocan dos hilos (la interfaz y el callback de audio), así que cada llamada pasa por un candado. El
stream se puede reemplazar (las pruebas lo hacen sin abrir ningún dispositivo)."""
from __future__ import annotations

import threading
from collections.abc import Callable

import numpy as np

from zapada.errors import CodedError
from zapada.mix_pipeline import MixPipeline

OUTPUT_CHANNELS = 2
OUTPUT_LATENCY = "low"


class MixOutput:
    def __init__(self, pipeline: MixPipeline, block_frames: int = 512, stream_factory: Callable | None = None) -> None:
        self._pipeline = pipeline
        self._lock = threading.Lock()
        self._block_frames = block_frames
        self._stream_factory = stream_factory
        self._stream = None
        self.blocks = 0
        self.underflows = 0

    def start(self) -> None:
        """Abre la salida y arranca el callback; lanza CodedError si el dispositivo no se puede abrir."""
        factory = self._stream_factory or _default_stream_factory
        try:
            self._stream = factory(
                samplerate=self._pipeline.sample_rate, channels=OUTPUT_CHANNELS, blocksize=self._block_frames,
                dtype="float32", latency=OUTPUT_LATENCY, callback=self._on_audio)
            self._stream.start()
        except OSError as error:
            raise CodedError("mix-device-failed", str(error)) from error

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None

    def _on_audio(self, outdata, frame_count, _time_info, status) -> None:
        if status.output_underflow:
            self.underflows += 1
        with self._lock:
            block = self._pipeline.read(frame_count)
        outdata[:] = block.T
        self.blocks += 1

    def call(self, action: Callable[[MixPipeline], None]) -> None:
        """Ejecuta una orden sobre el pipeline (ganancias, búsqueda, velocidad) con el candado del callback."""
        with self._lock:
            action(self._pipeline)

    def media_frame(self) -> float:
        """Muestra de la mezcla que se oye ahora: lo que entregó el pipeline menos la latencia del dispositivo, que
        informa PortAudio (el stream tiene su latencia de salida en segundos)."""
        with self._lock:
            device_seconds = float(getattr(self._stream, "latency", 0.0) or 0.0)
            return self._pipeline.media_frame() - device_seconds * self._pipeline.sample_rate * self._pipeline.speed


def _default_stream_factory(**options):
    try:
        import sounddevice
    except OSError as error:
        raise CodedError("mix-device-failed", str(error)) from error
    return sounddevice.OutputStream(**options)
