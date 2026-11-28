"""Salida de audio con callback para el piano en vivo: sounddevice sobre PortAudio (ALSA, que en esta máquina pasa por
PipeWire). El callback corre en el hilo de audio de PortAudio; el render pesado (sfizz) suelta el GIL. Sin Qt."""
from __future__ import annotations

import time
from collections.abc import Callable

import numpy as np

from piano_lab.errors import CodedError

CHANNELS = 2
# 50 ms de buffer pedidos a PortAudio: con "low" (unos 11 ms) la máquina cargada vacía el buffer cientos de veces por
# minuto; la latencia se compensa con el tiempo de DAC, así que solo retrasa la respuesta a pausa y salto.
OUTPUT_LATENCY = 0.05


class SoundDeviceOutput:
    """Un flujo de salida estéreo float32 de bloque fijo. Cuenta los bloques, los vacíos de buffer (underflows) y el
    tiempo de CPU del callback, para medir."""

    def __init__(self, render: Callable[[np.ndarray, float], None], sample_rate: int, block_frames: int,
                 latency: str | float = OUTPUT_LATENCY) -> None:
        self._render = render
        self.requested_latency = latency
        self.sample_rate = sample_rate
        self.block_frames = block_frames
        self._stream = None
        self.blocks = 0
        self.underflows = 0
        self.busy_seconds = 0.0
        self.latency = 0.0

    def start(self) -> None:
        """Abre y arranca el flujo; lanza CodedError si PortAudio no puede abrir la salida."""
        try:
            import sounddevice
        except OSError as error:
            raise CodedError("live-piano-device-failed", str(error)) from error
        try:
            self._stream = sounddevice.OutputStream(
                samplerate=self.sample_rate, blocksize=self.block_frames, channels=CHANNELS, dtype="float32",
                latency=self.requested_latency, callback=self._callback)
            self.latency = float(self._stream.latency)
            self._stream.start()
        except sounddevice.PortAudioError as error:
            self._stream = None
            raise CodedError("live-piano-device-failed", str(error)) from error

    def _callback(self, output: np.ndarray, _frames: int, timing, status) -> None:
        began = time.perf_counter()
        if status.output_underflow:
            self.underflows += 1
        lead = timing.outputBufferDacTime - timing.currentTime
        heard_at = time.monotonic() + (lead if 0.0 < lead < 1.0 else self.latency)
        self._render(output, heard_at)
        self.blocks += 1
        self.busy_seconds += time.perf_counter() - began

    def stop(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()
            stream.close()
