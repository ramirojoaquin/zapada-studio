"""Mixer pipeline: a single Rubber Band instance, sync after seeking, live M and end of the work."""
import itertools
from pathlib import Path

import numpy as np
import pytest
import soundfile

import zapada.audio.mix_pipeline as mix_pipeline
from zapada.audio.mix_pipeline import MixPipeline
from zapada.audio.track_mix import StemSource

RATE = 44100
BLOCK = 512


def write_tone(path: Path, frequency: float, seconds: float) -> None:
    t = np.arange(int(seconds * RATE)) / RATE
    tone = (0.3 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), RATE, subtype="FLOAT")


@pytest.fixture
def two_tracks(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 6.0)
    write_tone(tmp_path / "b.wav", 330.0, 6.0)
    sources = {"a": StemSource("a", tmp_path / "a.wav", RATE), "b": StemSource("b", tmp_path / "b.wav", RATE)}
    yield sources, int(6.0 * RATE)
    for source in sources.values():
        source.close()


def read_all(pipeline: MixPipeline, frames: int) -> np.ndarray:
    chunks = []
    done = 0
    while done < frames:
        chunks.append(pipeline.read(BLOCK))
        done += BLOCK
    return np.concatenate(chunks, axis=1)[:, :frames]


def dominant_frequency(signal: np.ndarray) -> float:
    spectrum = np.abs(np.fft.rfft(signal[0] * np.hanning(len(signal[0]))))
    return float(np.fft.rfftfreq(len(signal[0]), 1.0 / RATE)[np.argmax(spectrum)])


def test_one_stretcher_instance_serves_the_whole_mix(two_tracks, monkeypatch):
    sources, total = two_tracks
    created = []
    original = mix_pipeline.RealtimeStretcher

    def counting(*args, **kwargs):
        created.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(mix_pipeline, "RealtimeStretcher", counting)
    pipeline = MixPipeline(sources, RATE, total)
    read_all(pipeline, RATE)
    pipeline.close()
    assert len(created) == 1


def test_both_tracks_sound_together_at_unit_speed(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    out = read_all(pipeline, RATE * 2)
    spectrum = np.abs(np.fft.rfft(out[0][RATE:] * np.hanning(RATE)))
    freqs = np.fft.rfftfreq(RATE, 1.0 / RATE)
    assert spectrum[np.argmin(np.abs(freqs - 220))] > 0.1 * spectrum.max()
    assert spectrum[np.argmin(np.abs(freqs - 330))] > 0.1 * spectrum.max()
    pipeline.close()


def test_a_muted_track_disappears_live_without_a_restart(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    read_all(pipeline, RATE)
    pipeline.set_gains({"a": 0.0, "b": 1.0})
    out = read_all(pipeline, RATE)[:, RATE // 2:]
    assert dominant_frequency(out) == pytest.approx(330, abs=8)
    pipeline.close()


def test_seek_moves_all_tracks_to_the_same_frame(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    read_all(pipeline, RATE)
    pipeline.seek(RATE * 3)
    assert pipeline.media_frame() == pytest.approx(RATE * 3, abs=1)
    out = read_all(pipeline, RATE)
    assert np.max(np.abs(out)) > 0.05
    pipeline.close()


def test_seek_fades_in_from_silence(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    read_all(pipeline, RATE)
    pipeline.seek(RATE)
    out = pipeline.read(BLOCK)
    assert abs(out[0, 0]) < 1e-3
    pipeline.close()


def test_slower_speed_plays_longer_and_tracks_media_time(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total, speed=0.5)
    read_all(pipeline, RATE * 2)
    assert pipeline.media_frame() == pytest.approx(RATE * 1.0, rel=0.05)
    pipeline.close()


def test_past_the_end_the_output_is_silence(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    pipeline.seek(total - 2048)
    read_all(pipeline, RATE)
    tail = pipeline.read(BLOCK * 4)
    assert np.all(tail[:, -BLOCK:] == 0.0)
    pipeline.close()


def write_impulse(path: Path, at_seconds: float, seconds: float) -> None:
    signal = np.zeros(int(seconds * RATE), dtype=np.float32)
    signal[int(at_seconds * RATE)] = 0.9
    soundfile.write(str(path), np.stack([signal, signal], axis=1), RATE, subtype="FLOAT")


@pytest.mark.parametrize("is_coupled, speed, pitch", [
    (False, 1.0, 0), (False, 0.8, 0), (False, 1.5, 0), (False, 0.8, 3), (False, 1.0, -5), (True, 1.0, 3),
    (True, 1.0, -5),
])
def test_after_a_seek_each_sample_sounds_where_the_media_time_says(tmp_path, is_coupled, speed, pitch):
    """The stretcher preamble is discarded: an impulse at 2 s comes out when media_frame says 2 s (error < 5 ms)."""
    write_impulse(tmp_path / "imp.wav", 2.0, 4.0)
    pipeline = MixPipeline({"a": StemSource("a", tmp_path / "imp.wav", RATE)}, RATE, RATE * 4, speed, pitch, is_coupled)
    pipeline.seek(RATE)
    out = np.concatenate([pipeline.read(BLOCK) for _ in range(400)], axis=1)
    heard_at = RATE + int(np.argmax(np.abs(out[0]))) * pipeline.speed
    assert abs(heard_at - 2 * RATE) / RATE < 0.005
    pipeline.close()


def test_loop_wraps_the_media_time_and_the_audio(tmp_path):
    write_impulse(tmp_path / "imp.wav", 1.5, 4.0)
    pipeline = MixPipeline({"a": StemSource("a", tmp_path / "imp.wav", RATE)}, RATE, RATE * 4)
    pipeline.set_loop(RATE, 2 * RATE)
    pipeline.seek(RATE)
    out = read_all(pipeline, int(3.2 * RATE))
    peaks = np.flatnonzero(np.abs(out[0]) > 0.3)
    groups = [peaks[0], *[later for earlier, later in itertools.pairwise(peaks) if later - earlier > RATE // 10]]
    assert len(groups) == 3
    assert np.diff(groups) == pytest.approx([RATE, RATE], abs=RATE * 0.005)
    assert RATE <= pipeline.media_frame() < 2 * RATE
    pipeline.close()


def test_a_loop_set_after_its_end_does_not_jump_back(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    pipeline.seek(3 * RATE)
    pipeline.set_loop(RATE, 2 * RATE)
    read_all(pipeline, RATE)
    assert pipeline.media_frame() == pytest.approx(4 * RATE, rel=0.01)
    pipeline.close()


def test_coupled_mode_resamples_without_the_stretcher(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total, pitch_semitones=12, is_coupled=True)
    assert pipeline.speed == pytest.approx(2.0)
    pipeline.set_gains({"a": 1.0, "b": 0.0})
    out = read_all(pipeline, RATE)[:, RATE // 4:]
    assert dominant_frequency(out) == pytest.approx(440, abs=10)
    assert pipeline.media_frame() == pytest.approx(2 * RATE, rel=0.02)
    pipeline.close()


def test_switching_modes_keeps_the_position(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total, speed=0.8)
    read_all(pipeline, RATE)
    before = pipeline.media_frame()
    pipeline.set_audio(0.8, 2, True)
    assert pipeline.media_frame() == pytest.approx(before, abs=1)
    pipeline.set_audio(0.8, 2, False)
    assert pipeline.media_frame() == pytest.approx(before, abs=1)
    pipeline.close()


def test_proxy_pipeline_maps_proxy_frames_to_media_time(tmp_path):
    from zapada.audio.mix_pipeline import ProxyPipeline

    write_impulse(tmp_path / "proxy.wav", 2.5, 5.0)
    pipeline = ProxyPipeline(tmp_path / "proxy.wav", RATE, RATE * 4, proxy_speed=0.8)
    pipeline.seek(RATE)
    assert pipeline.media_frame() == pytest.approx(RATE, abs=1)
    out = read_all(pipeline, 2 * RATE)
    heard_proxy_frame = round(RATE / 0.8) + int(np.argmax(np.abs(out[0])))
    assert heard_proxy_frame == pytest.approx(2.5 * RATE, abs=2)
    pipeline.set_loop(RATE, 2 * RATE)
    pipeline.seek(RATE)
    read_all(pipeline, 3 * RATE)
    assert RATE <= pipeline.media_frame() < 2 * RATE
    # A position extrapolated past B, in work samples, stands for the same distance after A.
    assert pipeline.fold_into_loop(2 * RATE + RATE // 4) == pytest.approx(RATE + RATE // 4, abs=2)
    assert pipeline.fold_into_loop(RATE + RATE // 4) == RATE + RATE // 4
    pipeline.close()


def test_mix_pipeline_folds_positions_past_the_loop_end_only_while_armed(two_tracks):
    sources, total = two_tracks
    pipeline = MixPipeline(sources, RATE, total)
    assert pipeline.fold_into_loop(2.5 * RATE) == 2.5 * RATE
    pipeline.set_loop(RATE, 2 * RATE)
    assert pipeline.fold_into_loop(2.5 * RATE) == 1.5 * RATE
    pipeline.close()
