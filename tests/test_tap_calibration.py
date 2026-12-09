"""Calibración de la latencia con toques (COMP-06) sin interfaz: toques sintéticos de desfase conocido."""
from __future__ import annotations

import numpy as np
import pytest

from zapada.audio.tap_calibration import (
    BLOCK_FRAMES,
    CLICK_COUNT,
    CLICK_PERIOD_SECONDS,
    LEAD_SECONDS,
    SAMPLE_RATE,
    MicrophoneHits,
    TapCalibrationError,
    TapMetronome,
    estimate_tap_latency_ms,
    pair_taps,
)

CLICKS = [1.0 + index * 0.5 for index in range(14)]


def taps_with(latency_ms: float, jitter_ms: list[float] | None = None) -> list[float]:
    rng = np.random.default_rng(5)
    jitter = jitter_ms if jitter_ms is not None else list(rng.normal(0.0, 4.0, len(CLICKS)))
    return [click + latency_ms / 1000.0 + shake / 1000.0 for click, shake in zip(CLICKS, jitter, strict=True)]


@pytest.mark.parametrize("latency_ms", [0.0, 35.0, 87.65, 140.0, 220.0])
def test_known_latency_is_recovered_within_2_ms(latency_ms):
    assert estimate_tap_latency_ms(CLICKS, taps_with(latency_ms)) == pytest.approx(latency_ms, abs=2.0)


def test_first_taps_and_outliers_are_discarded():
    jitter = [90.0, -60.0] + [0.0] * 12
    jitter[6], jitter[9] = 120.0, -110.0
    assert estimate_tap_latency_ms(CLICKS, taps_with(60.0, jitter)) == pytest.approx(60.0, abs=0.5)


def test_pairing_uses_the_nearest_click():
    assert pair_taps([1.0, 1.5, 2.0], [1.62, 1.97]) == pytest.approx([0.12, -0.03])
    assert pair_taps([], [1.0]) == []


def test_few_taps_are_refused():
    with pytest.raises(TapCalibrationError) as raised:
        estimate_tap_latency_ms(CLICKS, taps_with(50.0)[:5])
    assert raised.value.info.code == "tap-latency-few-taps"


def test_taps_before_the_click_are_implausible():
    with pytest.raises(TapCalibrationError) as raised:
        estimate_tap_latency_ms(CLICKS, taps_with(-80.0, [0.0] * 14))
    assert raised.value.info.code == "tap-latency-implausible"


class FakeOutput:
    """Toca todo el tren de una vez, con un reloj que corre bloque a bloque desde `start_at`."""

    start_at = 100.0

    def __init__(self, render, sample_rate, block_frames, is_done):
        self.render, self.sample_rate, self.block_frames, self.is_done = render, sample_rate, block_frames, is_done
        self.rendered = []

    def start(self):
        block = 0
        while not self.is_done():
            output = np.zeros((self.block_frames, 2), dtype=np.float32)
            self.render(output, self.start_at + block * self.block_frames / self.sample_rate)
            self.rendered.append(output)
            block += 1

    def stop(self):
        pass


def test_metronome_times_each_click_at_its_sample():
    holder = {}

    def factory(render, sample_rate, block_frames):
        holder["output"] = FakeOutput(render, sample_rate, block_frames, lambda: holder["metronome"].is_finished)
        return holder["output"]

    holder["metronome"] = metronome = TapMetronome(factory)
    metronome.start()
    assert len(metronome.click_times) == CLICK_COUNT and metronome.is_finished
    assert np.diff(metronome.click_times) == pytest.approx([CLICK_PERIOD_SECONDS] * (CLICK_COUNT - 1), abs=1e-6)
    assert metronome.click_times[0] == pytest.approx(FakeOutput.start_at + LEAD_SECONDS, abs=1e-6)
    sound = np.concatenate(holder["output"].rendered)
    first = round(LEAD_SECONDS * SAMPLE_RATE)
    assert np.max(np.abs(sound[:first])) == 0.0 and np.max(np.abs(sound[first:first + 480])) > 0.1


def test_microphone_hits_are_stamped_inside_the_block():
    taps = []
    now = [50.0]
    hits = MicrophoneHits(taps.append, clock=lambda: now[0])
    quiet = np.zeros(BLOCK_FRAMES, dtype=np.float32)
    hits.on_block(quiet, SAMPLE_RATE)
    block = quiet.copy()
    block[100:] = 0.5
    now[0] = 50.1
    hits.on_block(block, SAMPLE_RATE)
    assert taps == [pytest.approx(50.1 - (BLOCK_FRAMES - 100) / SAMPLE_RATE)]
    now[0] = 50.11
    hits.on_block(block, SAMPLE_RATE)
    assert len(taps) == 1
