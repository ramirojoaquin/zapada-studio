"""Pipeline del mezclador: una sola instancia de Rubber Band, sincronía tras búsqueda, M en vivo y final de la obra."""
from pathlib import Path

import numpy as np
import pytest
import soundfile

import zapada.mix_pipeline as mix_pipeline
from zapada.mix_pipeline import MixPipeline
from zapada.track_mix import StemSource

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
