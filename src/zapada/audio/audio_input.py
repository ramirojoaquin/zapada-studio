"""Audio input (the microphone): a single open device at a time, chosen in Settings, that hands its blocks to whoever
asks for them (the tuner and the latency calibration).

`InputBackend` is the interface with the audio system: `SoundDeviceBackend` uses sounddevice over PortAudio and the
tests inject a fake device (tests/fake_audio_input.py), so nothing opens a real microphone. Without Qt: the blocks
arrive from the backend's audio thread and whoever receives them has to be fast and thread-safe.
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from zapada.audio.output_devices import OutputSettings, resolve_device
from zapada.errors import CodedError

# Choosing this name is using the system's default microphone.
SYSTEM_DEFAULT_DEVICE = ""
# Capture block: 1024 samples (about 21 ms at 48 kHz), a good point between latency and callback cost.
BLOCK_FRAMES = 1024

logger = logging.getLogger(__name__)

BlockListener = Callable[[np.ndarray, int], None]


@dataclass(frozen=True)
class InputDevice:
    """A microphone the system offers: its name (what is saved in Settings) and its sample rate."""

    name: str
    sample_rate: int


class InputStream(Protocol):
    """An open capture stream: `start` begins handing out blocks and `stop` closes it."""

    sample_rate: int

    def start(self) -> None: ...

    def stop(self) -> None: ...


class InputBackend(Protocol):
    """What the app needs from the audio system to capture."""

    def list_devices(self) -> list[InputDevice]: ...

    def open_stream(self, device_name: str, block_frames: int, on_block: BlockListener) -> InputStream:
        """Opens (without starting) a mono stream; `on_block(mono float32 block, rate)` runs on the audio thread."""
        ...

    def record_loopback(self, device_name: str, signal: np.ndarray, sample_rate: int,
                        output: OutputSettings) -> np.ndarray:
        """Plays `signal` through `output` and records the chosen input at the same time; returns what was
        recorded, with the same length and the first sample aligned with the start of playback."""
        ...


class SoundDeviceBackend:
    """Capture with sounddevice (PortAudio): ALSA, which on Linux goes through PipeWire."""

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

    def record_loopback(self, device_name: str, signal: np.ndarray, sample_rate: int,
                        output: OutputSettings) -> np.ndarray:
        library = self._library()
        try:
            device = device_name or None
            recorded = library.playrec(signal.reshape(-1, 1), samplerate=sample_rate, channels=1,
                                       device=(device, resolve_device(output, library)), dtype="float32",
                                       blocking=True)
        except (library.PortAudioError, ValueError) as error:
            raise CodedError("audio-input-device-failed", str(error)) from error
        except CodedError as error:
            raise CodedError("audio-input-device-failed", error.info.detail) from error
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
    """The app's microphone. It opens the chosen device when someone subscribes and closes it with the last one to
    leave: there are never 2 open streams. Changing device reopens it without the subscribers noticing."""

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
        """Chooses the device; if a stream is open it closes it and opens the new one. Raises CodedError if it does
        not open."""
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
        """Starts handing blocks to `listener` (opening the device if it is the first one). If the device does not
        open, the listener is not subscribed."""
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

    def record_loopback(self, signal: np.ndarray, sample_rate: int,
                        output: OutputSettings | None = None) -> np.ndarray:
        """Plays the signal through `output` (the one chosen in Settings > Audio) and records it through the chosen
        device. The capture stream is closed during the measurement (the device is not opened 2 times) and reopened at
        the end."""
        was_open = self._stream is not None
        self._close_stream()
        try:
            return self.backend.record_loopback(self._device_name, signal, sample_rate, output or OutputSettings())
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
