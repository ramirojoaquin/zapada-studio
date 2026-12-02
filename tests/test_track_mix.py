"""Mezcla de pistas: ganancias con M y S, lectura sincronizada y rampa de los cambios."""
from pathlib import Path

import numpy as np
import pytest
import soundfile

from zapada.errors import CodedError
from zapada.track_mix import StemSource, TrackState, audible_gains, render_block

SAMPLE_RATE = 44100


def write_tone(path: Path, frequency: float, frames: int, channels: int = 2) -> None:
    t = np.arange(frames) / SAMPLE_RATE
    tone = (0.25 * np.sin(2 * np.pi * frequency * t)).astype(np.float32)
    data = np.stack([tone] * channels, axis=1)
    soundfile.write(str(path), data, SAMPLE_RATE, subtype="FLOAT")


def test_gain_is_volume_when_not_muted_and_no_solo():
    tracks = [TrackState("voz", 50), TrackState("bajo", 100)]
    assert audible_gains(tracks) == {"voz": 0.5, "bajo": 1.0}


def test_mute_silences_only_its_track():
    tracks = [TrackState("voz", 100, is_muted=True), TrackState("bajo", 80)]
    assert audible_gains(tracks) == {"voz": 0.0, "bajo": 0.8}


def test_solo_leaves_only_soloed_tracks_and_keeps_their_volume():
    tracks = [TrackState("voz", 60, is_soloed=True), TrackState("bajo", 100), TrackState("piano", 100, is_soloed=True)]
    assert audible_gains(tracks) == {"voz": 0.6, "bajo": 0.0, "piano": 1.0}


def test_mute_wins_over_solo_on_the_same_track():
    tracks = [TrackState("voz", 100, is_muted=True, is_soloed=True), TrackState("bajo", 100)]
    assert audible_gains(tracks) == {"voz": 0.0, "bajo": 0.0}


def test_volume_is_clamped_between_zero_and_full():
    assert audible_gains([TrackState("a", 150), TrackState("b", -5)]) == {"a": 1.0, "b": 0.0}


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
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE), "b": StemSource("b", tmp_path / "b.wav", SAMPLE_RATE)}
    mix = render_block(sources, {"a": 1.0, "b": 0.5}, 0, 1000)
    expected = sources["a"].read(0, 1000) * 1.0 + sources["b"].read(0, 1000) * 0.5
    assert np.allclose(mix, expected, atol=1e-6)
    for source in sources.values():
        source.close()


def test_render_at_the_same_frame_keeps_tracks_in_sync_after_a_seek(tmp_path):
    write_tone(tmp_path / "a.wav", 220.0, 5000)
    write_tone(tmp_path / "b.wav", 330.0, 5000)
    sources = {"a": StemSource("a", tmp_path / "a.wav", SAMPLE_RATE), "b": StemSource("b", tmp_path / "b.wav", SAMPLE_RATE)}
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
