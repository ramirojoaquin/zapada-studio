"""Mezcla de pistas: lectura sincronizada, rampa de los cambios, picos y niveles para los vúmetros."""
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.audio.track_mix import StemSource, open_sources, render_block, track_levels
from zapada.errors import CodedError

SAMPLE_RATE = 44100


def write_tone(path: Path, frequency: float, frames: int, channels: int = 2) -> None:
    t = np.arange(frames) / SAMPLE_RATE
    tone = (0.25 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    data = np.stack([tone] * channels, axis=1)
    soundfile.write(str(path), data, SAMPLE_RATE, subtype="FLOAT")


def test_stem_source_reads_the_same_frames_as_a_full_read(tmp_path):
    path = tmp_path / "tono.wav"
    write_tone(path, 220.0, SAMPLE_RATE)
    source = StemSource("tono", path, SAMPLE_RATE)
    full = source.read(0, 1000)
    later = source.read(500, 500)
    assert np.allclose(full[:, 500:1000], later, atol=1e-6)
    source.close()


def test_stem_source_pads_with_silence_past_the_end(tmp_path):
    path = tmp_path / "corto.wav"
    write_tone(path, 220.0, 100)
    source = StemSource("corto", path, SAMPLE_RATE)
    block = source.read(90, 50)
    assert block.shape == (2, 50)
    assert np.all(block[:, 10:] == 0.0)
    source.close()


def test_stem_source_duplicates_a_mono_file_to_stereo(tmp_path):
    path = tmp_path / "mono.wav"
    write_tone(path, 220.0, 400, channels=1)
    source = StemSource("mono", path, SAMPLE_RATE)
    block = source.read(0, 400)
    assert np.allclose(block[0], block[1])
    source.close()


def test_stem_source_rejects_another_sample_rate(tmp_path):
    path = tmp_path / "rate.wav"
    write_tone(path, 220.0, 100)
    with pytest.raises(CodedError) as error:
        StemSource("rate", path, 48000)
    assert error.value.info.code == "mix-stem-rate"


def test_render_sums_the_tracks_with_their_gains(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 2000)
    write_tone(tmp_path / "b.wav", 330.0, 2000)
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE),
               "b": StemSource("b", tmp_path / "b.wav", SAMPLE_RATE)}
    mix = render_block(sources, {"a": 1.0, "b": 0.5}, 0, 1000)
    expected = sources["a"].read(0, 1000) * 1.0 + sources["b"].read(0, 1000) * 0.5
    assert np.allclose(mix, expected, atol=1e-6)
    for source in sources.values():
        source.close()


def test_render_at_the_same_frame_keeps_tracks_in_sync_after_a_seek(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 5000)
    write_tone(tmp_path / "b.wav", 330.0, 5000)
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE),
               "b": StemSource("b", tmp_path / "b.wav", SAMPLE_RATE)}
    gains = {"a": 1.0, "b": 1.0}
    first = render_block(sources, gains, 3000, 500)
    again = render_block(sources, gains, 3000, 500)
    assert np.array_equal(first, again)
    for source in sources.values():
        source.close()


def test_gain_change_is_ramped_without_a_step(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 4000)
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE)}
    ramp = 441
    mix = render_block(sources, {"a": 0.0}, 0, 1000, previous_gains={"a": 1.0}, ramp_frames=ramp)
    raw = sources["a"].read(0, 1000)
    assert np.allclose(mix[:, ramp:], 0.0)
    step = np.max(np.abs(np.diff(mix[0, :ramp + 1])))
    assert step <= np.max(np.abs(np.diff(raw[0, :ramp + 1]))) + 1e-6
    sources["a"].close()


def test_render_reports_the_peak_of_each_source_with_its_gain(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 2000)
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE)}
    peaks: dict[str, tuple[float, float]] = {}
    render_block(sources, {"a": 0.5}, 0, 1000, peaks=peaks)
    assert peaks["a"] == pytest.approx((0.125, 0.125), abs=1e-3)
    sources["a"].close()


def test_track_levels_clamp_and_give_a_parent_the_loudest_child():
    levels = track_levels({"drums": (0.0, 0.0), "kick": (0.4, 0.1), "snare": (1.7, 0.3), "bass": (0.2, 0.2)},
                          {"drums": ["kick", "snare"]})
    assert levels == {"drums": (1.0, 0.3), "kick": (0.4, 0.1), "snare": (1.0, 0.3), "bass": (0.2, 0.2)}


def test_open_sources_closes_what_it_opened_when_one_fails(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 100)
    with pytest.raises(CodedError) as error:
        open_sources({"a": str(tmp_path / "a.wav"), "b": str(tmp_path / "falta.wav")}, SAMPLE_RATE)
    assert error.value.info.code == "mix-stem-unreadable"
