"""Panorama en la mezcla: ley de potencia constante, balance de las pistas estéreo, rampa sin saltos y vúmetros por
canal."""
import math
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.audio.track_mix import StemSource, pan_gains, render_block

SAMPLE_RATE = 44100


def write_tone(path: Path, frames: int, channels: int) -> None:
    t = np.arange(frames) / SAMPLE_RATE
    tone = (0.25 * np.sin(2 * np.pi * 220.0 * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone] * channels, axis=1), SAMPLE_RATE, subtype="FLOAT")


def make_source(tmp_path: Path, channels: int) -> StemSource:
    write_tone(tmp_path / "a.wav", 4000, channels)
    return StemSource("a", tmp_path / "a.wav", SAMPLE_RATE)


def test_a_mono_pan_at_the_center_changes_nothing_and_the_power_is_constant():
    assert pan_gains(0.0, is_mono=True) == pytest.approx((1.0, 1.0))
    for pan in np.linspace(-1.0, 1.0, 21):
        left, right = pan_gains(float(pan), is_mono=True)
        assert left ** 2 + right ** 2 == pytest.approx(2.0)


def test_a_mono_pan_to_the_ends_leaves_one_channel_only():
    left, right = pan_gains(-1.0, is_mono=True)
    assert right == pytest.approx(0.0, abs=1e-12) and left == pytest.approx(math.sqrt(2.0))
    left, right = pan_gains(1.0, is_mono=True)
    assert left == pytest.approx(0.0, abs=1e-12) and right == pytest.approx(math.sqrt(2.0))


def test_a_stereo_track_is_balanced_not_panned():
    assert pan_gains(0.0, is_mono=False) == (1.0, 1.0)
    left, right = pan_gains(-0.5, is_mono=False)
    assert left == 1.0 and right == pytest.approx(math.cos(math.pi / 4))
    left, right = pan_gains(1.0, is_mono=False)
    assert right == 1.0 and left == pytest.approx(0.0, abs=1e-12)


def test_pan_values_beyond_the_ends_are_clamped():
    assert pan_gains(5.0, is_mono=False) == pan_gains(1.0, is_mono=False)


def test_render_block_with_pan_zero_equals_the_unpanned_mix(tmp_path):
    source = make_source(tmp_path, 1)
    plain = render_block({"a": source}, {"a": 0.8}, 0, 1000)
    centered = render_block({"a": source}, {"a": 0.8}, 0, 1000, pans={"a": 0.0})
    assert np.allclose(plain, centered, atol=1e-7)
    source.close()


def test_render_block_pans_a_mono_stem_to_one_side(tmp_path):
    source = make_source(tmp_path, 1)
    mix = render_block({"a": source}, {"a": 1.0}, 0, 1000, pans={"a": -1.0})
    assert np.max(np.abs(mix[1])) == pytest.approx(0.0, abs=1e-7)
    assert np.max(np.abs(mix[0])) == pytest.approx(0.25 * math.sqrt(2.0), abs=1e-2)
    source.close()


def test_a_pan_change_is_ramped_without_a_step(tmp_path):
    source = make_source(tmp_path, 1)
    ramp = 441
    mix = render_block({"a": source}, {"a": 1.0}, 0, 1000, previous_gains={"a": 1.0}, ramp_frames=ramp,
                       pans={"a": 1.0}, previous_pans={"a": -1.0})
    raw = source.read(0, 1000)[0]
    assert np.max(np.abs(np.diff(mix[0]))) <= np.max(np.abs(np.diff(raw))) * math.sqrt(2.0) + 1e-6
    assert np.max(np.abs(np.diff(mix[1]))) <= np.max(np.abs(np.diff(raw))) * math.sqrt(2.0) + 1e-6
    assert np.max(np.abs(mix[0, ramp:])) == pytest.approx(0.0, abs=1e-7)
    assert np.max(np.abs(mix[1, :5])) == pytest.approx(0.0, abs=1e-2)
    source.close()


def test_peaks_are_reported_per_channel_after_the_pan(tmp_path):
    source = make_source(tmp_path, 1)
    peaks: dict[str, tuple[float, float]] = {}
    render_block({"a": source}, {"a": 1.0}, 0, 1000, peaks=peaks, pans={"a": -1.0})
    left, right = peaks["a"]
    assert left == pytest.approx(0.25 * math.sqrt(2.0), abs=1e-2)
    assert right == pytest.approx(0.0, abs=1e-7)
    source.close()
