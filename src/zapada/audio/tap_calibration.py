"""Manual input latency calibration, with taps. Without Qt.

The app gives a regular click and the person taps along with it (a key or a hit on the microphone). Each
tap is paired with the nearest click and its offset is that input's latency plus how much the person ran ahead or
behind. The first taps are discarded (they have not found the pulse yet) and so are the outlier deviations, and the
median of the rest is the latency, in the same field (`input_latency_ms`) the loopback calibration uses.
"""
from __future__ import annotations

import time
from collections.abc import Callable
from statistics import median
from typing import Protocol

import numpy as np

from zapada.audio.audio_output import SAMPLE_RATE
from zapada.audio.latency_calibration import MILLISECONDS, make_click_train
from zapada.errors import CodedError

CLICK_PERIOD_SECONDS = 0.5
CLICK_COUNT = 14
LEAD_SECONDS = 1.0
TAIL_SECONDS = 0.5
# The first taps are discarded: the person is still finding the pulse.
DISCARD_FIRST_TAPS = 2
# A tap is an outlier if it is further from the median than this many median absolute deviations, with a floor in
# milliseconds so a very even group does not discard everything.
OUTLIER_MAD_FACTOR = 3.0
MIN_OUTLIER_MS = 25.0
# With fewer valid taps than this the measurement is not reliable.
MIN_TAPS = 5
# More than half the spacing between clicks is confused with the next click.
MAX_LATENCY_MS = CLICK_PERIOD_SECONDS * 1000.0 / 2
# Hit on the microphone: a sample that exceeds this level and HIT_RATIO times the background noise.
HIT_LEVEL = 0.05
HIT_RATIO = 6.0
HIT_REFRACTORY_SECONDS = 0.15
NOISE_SMOOTHING_BLOCKS = 8.0


class TapCalibrationError(CodedError):
    """The tap calibration could not give a reliable latency."""


class ClickOutput(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...


# Opens the click's output (render, sample rate) on the driver, device and buffer chosen in Settings > Audio.
OutputFactory = Callable[[Callable[[np.ndarray, float], None], int], ClickOutput]


def pair_taps(click_times: list[float], tap_times: list[float]) -> list[float]:
    """The offset (s) of each tap from the nearest click, in tap order."""
    if not click_times:
        return []
    clicks = np.asarray(click_times)
    return [float(tap - clicks[int(np.argmin(np.abs(clicks - tap)))]) for tap in tap_times]


def estimate_tap_latency_ms(click_times: list[float], tap_times: list[float]) -> float:
    """The latency (ms) as the median of the offsets, without the first taps or the outliers. Raises
    `tap-latency-few-taps` if too few remain and `tap-latency-implausible` if the result is negative (the person
    tapped before the click: there is no latency to subtract) or greater than MAX_LATENCY_MS."""
    offsets_ms = [offset * MILLISECONDS for offset in pair_taps(click_times, tap_times)][DISCARD_FIRST_TAPS:]
    if len(offsets_ms) < MIN_TAPS:
        raise TapCalibrationError("tap-latency-few-taps",
                                  f"{len(offsets_ms)} taps after the first {DISCARD_FIRST_TAPS}")
    center = median(offsets_ms)
    spread = median(abs(offset - center) for offset in offsets_ms)
    limit = max(MIN_OUTLIER_MS, OUTLIER_MAD_FACTOR * spread)
    kept = [offset for offset in offsets_ms if abs(offset - center) <= limit]
    if len(kept) < MIN_TAPS:
        raise TapCalibrationError("tap-latency-few-taps", f"{len(kept)} regular taps")
    latency = median(kept)
    if not 0.0 <= latency <= MAX_LATENCY_MS:
        raise TapCalibrationError("tap-latency-implausible", f"{latency:.1f} ms")
    return latency


class TapMetronome:
    """The calibration's regular click. It plays CLICK_COUNT clicks through the output and notes at which instant (clock
    `time.monotonic`) each one leaves through the speaker, the same clock the taps are stamped with."""

    def __init__(self, output_factory: OutputFactory, period_seconds: float = CLICK_PERIOD_SECONDS,
                 click_count: int = CLICK_COUNT) -> None:
        self._train, self._starts = make_click_train(SAMPLE_RATE, period_seconds, click_count, LEAD_SECONDS,
                                                     TAIL_SECONDS)
        self._cursor = 0
        self.click_times: list[float] = []
        self._output = output_factory(self._render, SAMPLE_RATE)

    @property
    def is_finished(self) -> bool:
        return self._cursor >= len(self._train)

    def start(self) -> None:
        self._output.start()

    def stop(self) -> None:
        self._output.stop()

    def _render(self, output: np.ndarray, heard_at: float) -> None:
        """Fills a stereo block; `heard_at` is when its first sample sounds."""
        output[:] = 0.0
        frames = len(output)
        block = self._train[self._cursor:self._cursor + frames]
        output[:len(block), :] = block[:, None]
        for index, start in enumerate(self._starts):
            if self._cursor <= start < self._cursor + frames and len(self.click_times) == index:
                self.click_times.append(heard_at + (start - self._cursor) / SAMPLE_RATE)
        self._cursor += frames


class MicrophoneHits:
    """Turns the microphone's blocks into taps: stamps each hit with `clock` minus the age the block carries. The
    blocks arrive from the audio thread; `on_tap` is called from that thread."""

    def __init__(self, on_tap: Callable[[float], None], clock: Callable[[], float] = time.monotonic) -> None:
        self._on_tap = on_tap
        self._clock = clock
        self._noise = 0.0
        self._quiet_until = 0.0

    def on_block(self, block: np.ndarray, sample_rate: int) -> None:
        arrived = self._clock()
        threshold = max(HIT_LEVEL, self._noise * HIT_RATIO)
        over = np.flatnonzero(np.abs(block) >= threshold)
        if len(over) == 0 or arrived < self._quiet_until:
            level = float(np.sqrt(np.mean(np.square(block)))) if len(block) else 0.0
            self._noise += (level - self._noise) / NOISE_SMOOTHING_BLOCKS
            return
        self._quiet_until = arrived + HIT_REFRACTORY_SECONDS
        self._on_tap(arrived - (len(block) - int(over[0])) / sample_rate)
