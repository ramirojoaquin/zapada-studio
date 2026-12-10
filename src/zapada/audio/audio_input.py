"""Entrada de audio (el micrófono): un solo dispositivo abierto a la vez, elegido en Ajustes, que reparte sus bloques
a quien los pide (el afinador, la calibración de latencia y, más adelante, la evaluación y la grabación).

`InputBackend` es la interfaz con el sistema de audio: `SoundDeviceBackend` usa sounddevice sobre PortAudio y los tests
inyectan un dispositivo falso (tests/fake_audio_input.py), de modo que nada abre un micrófono real. Sin Qt: los
bloques llegan desde el hilo de audio del backend y quien los recibe tiene que ser rápido y seguro entre hilos.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from zapada.errors import CodedError

# Elegir este nombre es usar el micrófono por omisión del sistema.
SYSTEM_DEFAULT_DEVICE = ""
# Bloque de captura: 1024 muestras (unos 21 ms a 48 kHz), un buen punto entre latencia y costo de los callbacks.
BLOCK_FRAMES = 1024

logger = logging.getLogger(__name__)

BlockListener = Callable[[np.ndarray, int], None]


@dataclass(frozen=True)
class InputDevice:
    """Un micrófono que ofrece el sistema: su nombre (lo que se guarda en Ajustes) y su frecuencia de muestreo."""

    name: str
    sample_rate: int


class InputStream(Protocol):
    """Un flujo de captura abierto: `start` empieza a repartir bloques y `stop` lo cierra."""

    sample_rate: int

    def start(self) -> None: ...

    def stop(self) -> None: ...


class InputBackend(Protocol):
    """Lo que la app necesita del sistema de audio para capturar."""

    def list_devices(self) -> list[InputDevice]: ...

    def open_stream(self, device_name: str, block_frames: int, on_block: BlockListener) -> InputStream:
        """Abre (sin arrancar) un flujo mono; `on_block(bloque float32 mono, frecuencia)` corre en el hilo de audio."""
        ...

    def record_loopback(self, device_name: str, signal: np.ndarray, sample_rate: int) -> np.ndarray:
        """Reproduce `signal` por la salida por omisión y graba a la vez la entrada elegida; devuelve lo grabado, con
        el mismo largo y la primera muestra alineada con el inicio de la reproducción."""
        ...


class SoundDeviceBackend:
    """Captura con sounddevice (PortAudio): ALSA, que en Linux pasa por PipeWire."""

    @staticmethod
    def _library():
        try:
            import sounddevice
        except OSError as error:
            raise CodedError("audio-input-unavailable", str(error)) from error
        return sounddevice

    def list_devices(self) -> list[InputDevice]:
        library = self._library()
        try:
            devices = library.query_devices()
        except library.PortAudioError as error:
            raise CodedError("audio-input-unavailable", str(error)) from error
        return [InputDevice(str(device["name"]), int(device["default_samplerate"]))
                for device in devices if device["max_input_channels"] > 0]

    def open_stream(self, device_name: str, block_frames: int, on_block: BlockListener) -> InputStream:
        library = self._library()
        try:
            device = device_name or None
            sample_rate = int(library.query_devices(device, "input")["default_samplerate"])

            def callback(block, _frames, _timing, _status) -> None:
                on_block(np.ascontiguousarray(block[:, 0], dtype=np.float32), sample_rate)

            stream = library.InputStream(device=device, channels=1, samplerate=sample_rate, blocksize=block_frames,
                                         dtype="float32", callback=callback)
        except (library.PortAudioError, ValueError) as error:
            raise CodedError("audio-input-device-failed", str(error)) from error
        return _SoundDeviceStream(stream, sample_rate)

    def record_loopback(self, device_name: str, signal: np.ndarray, sample_rate: int) -> np.ndarray:
        library = self._library()
        try:
            device = device_name or None
            recorded = library.playrec(signal.reshape(-1, 1), samplerate=sample_rate, channels=1,
                                       device=(device, None), dtype="float32", blocking=True)
        except (library.PortAudioError, ValueError) as error:
            raise CodedError("audio-input-device-failed", str(error)) from error
        return recorded[:, 0]


def sounddevice_error() -> type[Exception]:
    return SoundDeviceBackend._library().PortAudioError


class _SoundDeviceStream:
    def __init__(self, stream, sample_rate: int) -> None:
        self._stream = stream
        self.sample_rate = sample_rate

    def start(self) -> None:
        try:
            self._stream.start()
        except sounddevice_error() as error:
            raise CodedError("audio-input-device-failed", str(error)) from error

    def stop(self) -> None:
        """Stops and closes the stream. A device unplugged mid-capture makes PortAudio fail on both calls: that is
        logged, not raised, because the stream is gone either way."""
        for close_step in (self._stream.stop, self._stream.close):
            try:
                close_step()
            except sounddevice_error() as error:
                logger.warning("PortAudio failed to %s the input stream: %s", close_step.__name__, error)


class AudioInput:
    """El micrófono de la app. Abre el dispositivo elegido cuando alguien se suscribe y lo cierra con el último que se
    va: nunca hay 2 flujos abiertos. Cambiar de dispositivo lo reabre sin que los suscriptores lo noten."""

    def __init__(self, backend: InputBackend, device_name: str = SYSTEM_DEFAULT_DEVICE) -> None:
        self.backend = backend
        self._device_name = device_name
        self._listeners: list[BlockListener] = []
        self._stream: InputStream | None = None

    @property
    def device_name(self) -> str:
        return self._device_name

    @property
    def is_open(self) -> bool:
        return self._stream is not None

    @property
    def sample_rate(self) -> int:
        return self._stream.sample_rate if self._stream is not None else 0

    def list_devices(self) -> list[InputDevice]:
        return self.backend.list_devices()

    def select_device(self, device_name: str) -> None:
        """Elige el dispositivo; si hay un flujo abierto lo cierra y abre el nuevo. Lanza CodedError si no abre."""
        if device_name == self._device_name:
            return
        previous_name = self._device_name
        self._device_name = device_name
        if self._stream is None:
            return
        self._close_stream()
        try:
            self._open_stream()
        except CodedError:
            self._device_name = previous_name
            try:
                self._open_stream()
            except CodedError as reopen_error:
                logger.error("Could not reopen the previous input device %r: %s", previous_name, reopen_error)
            raise

    def subscribe(self, listener: BlockListener) -> None:
        """Empieza a repartirle bloques a `listener` (abre el dispositivo si era el primero). Si no abre, no queda
        suscrito."""
        self._listeners.append(listener)
        if self._stream is None:
            try:
                self._open_stream()
            except CodedError:
                self._listeners.remove(listener)
                raise

    def unsubscribe(self, listener: BlockListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)
        if not self._listeners:
            self._close_stream()

    def close(self) -> None:
        self._listeners.clear()
        self._close_stream()

    def record_loopback(self, signal: np.ndarray, sample_rate: int) -> np.ndarray:
        """Reproduce la señal y la graba por el dispositivo elegido. El flujo de captura se cierra durante la
        medición (el dispositivo no se abre 2 veces) y se vuelve a abrir al terminar."""
        was_open = self._stream is not None
        self._close_stream()
        try:
            return self.backend.record_loopback(self._device_name, signal, sample_rate)
        finally:
            if was_open and self._listeners:
                try:
                    self._open_stream()
                except CodedError as error:
                    logger.error("Could not reopen the input device %r after the measurement: %s",
                                 self._device_name, error)

    def _open_stream(self) -> None:
        stream = self.backend.open_stream(self._device_name, BLOCK_FRAMES, self._deliver)
        stream.start()
        self._stream = stream

    def _close_stream(self) -> None:
        stream, self._stream = self._stream, None
        if stream is not None:
            stream.stop()

    def _deliver(self, block: np.ndarray, sample_rate: int) -> None:
        for listener in tuple(self._listeners):
            listener(block, sample_rate)
