"""A track that is read only for its meter: it moves its meter and adds nothing to what is heard."""
from pathlib import Path

import numpy as np
import soundfile

from zapada.audio.track_mix import StemSource, render_block

SAMPLE_RATE = 44100
FRAMES = 4000


def write_tone(path: Path, frequency: float) -> np.ndarray:
    tone = (0.25 * np.sin(2 * np.pi * frequency * np.arange(FRAMES) / SAMPLE_RATE)).astype(np.float32)
    soundfile.write(str(path), np.stack([tone, tone], axis=1), SAMPLE_RATE, subtype="FLOAT")
    return tone


def test_a_silent_metered_track_moves_its_meter_without_sounding(tmp_path):
    original = write_tone(tmp_path / "original.wav", 220.0)
    write_tone(tmp_path / "bass.wav", 110.0)
    sources = {"original": StemSource("original", tmp_path / "original.wav", SAMPLE_RATE),
               "bass": StemSource("bass", tmp_path / "bass.wav", SAMPLE_RATE)}
    peaks: dict[str, tuple[float, float]] = {}
    result = render_block(sources, {"original": 1.0, "bass": 0.0}, 0, FRAMES, peaks=peaks,
                          meter_gains={"bass": 0.5})
    assert np.max(np.abs(result[0] - original)) < 1e-6
    assert abs(peaks["bass"][0] - 0.125) < 1e-3 and abs(peaks["bass"][1] - 0.125) < 1e-3


def test_a_silent_track_out_of_the_meters_is_not_read(tmp_path):
    write_tone(tmp_path / "bass.wav", 110.0)
    sources = {"bass": StemSource("bass", tmp_path / "bass.wav", SAMPLE_RATE)}
    peaks: dict[str, tuple[float, float]] = {}
    result = render_block(sources, {"bass": 0.0}, 0, FRAMES, peaks=peaks, meter_gains={})
    assert not np.any(result) and "bass" not in peaks
