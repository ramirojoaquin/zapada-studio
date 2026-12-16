"""Fake input device: delivers synthetic audio in blocks and returns the signal with a known delay in the
calibration loop. Nothing opens a real microphone."""
from __future__ import annotations

import numpy as np

from zapada.audio.audio_input import BlockListener, InputDevice
from zapada.audio.output_devices import OutputSettings


class FakeInputStream:
    def __init__(self, backend: FakeInputBackend, device_name: str, block_frames: int, on_block: BlockListener):
        self.sample_rate = backend.sample_rate
        self.is_running = False
        self.device_name = device_name
        self._backend = backend
        self._block_frames = block_frames
        self._on_block = on_block

    def start(self) -> None:
        self.is_running = True
        self._backend.running_streams += 1

    def stop(self) -> None:
        if self.is_running:
            self.is_running = False
            self._backend.running_streams -= 1

    def push(self, samples: np.ndarray) -> None:
        """Delivers `samples` as if the microphone had captured them, in blocks."""
        for start in range(0, len(samples), self._block_frames):
            self._on_block(samples[start:start + self._block_frames].astype(np.float32), self.sample_rate)


class FakeInputBackend:
    def __init__(self, sample_rate: int = 48_000, loopback_delay_ms: float = 0.0) -> None:
        self.sample_rate = sample_rate
        self.loopback_delay_ms = loopback_delay_ms
        self.devices = [InputDevice("Microphone fake", sample_rate), InputDevice("Other microphone fake", sample_rate)]
        self.running_streams = 0
        self.streams: list[FakeInputStream] = []
        self.loopback_outputs: list[OutputSettings] = []

    def list_devices(self) -> list[InputDevice]:
        return list(self.devices)

    def open_stream(self, device_name: str, block_frames: int, on_block: BlockListener) -> FakeInputStream:
        stream = FakeInputStream(self, device_name, block_frames, on_block)
        self.streams.append(stream)
        return stream

    def record_loopback(self, device_name: str, signal: np.ndarray, sample_rate: int,
                        output: OutputSettings) -> np.ndarray:
        """The signal comes back with the configured delay (fractional, through a phase shift in frequency) and some
        noise."""
        self.loopback_outputs.append(output)
        delay_samples = self.loopback_delay_ms / 1000.0 * sample_rate
        spectrum = np.fft.rfft(signal)
        frequencies = np.fft.rfftfreq(len(signal))
        delayed = np.fft.irfft(spectrum * np.exp(-2j * np.pi * frequencies * delay_samples), n=len(signal))
        noise = np.random.default_rng(1).normal(0.0, 0.002, len(signal))
        return (delayed + noise).astype(np.float32)

    @property
    def active_stream(self) -> FakeInputStream | None:
        return next((stream for stream in self.streams if stream.is_running), None)
