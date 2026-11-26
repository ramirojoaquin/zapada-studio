import json

import numpy as np
import soundfile

from piano_lab import analyze


def tone(frequency, seconds, rate=22050):
    time = np.arange(int(seconds * rate)) / rate
    return (0.5 * np.sin(2 * np.pi * frequency * time)).astype(np.float32)


def test_image_shape_follows_contract():
    samples = tone(440.0, 3.0, analyze.ANALYSIS_SAMPLE_RATE)
    image = analyze.compute_cqt_image(samples, 3.0)
    assert image.dtype == np.uint8
    assert image.shape[0] == (analyze.MAX_PITCH - analyze.MIN_PITCH + 1) * analyze.BINS_PER_SEMITONE
    assert abs(image.shape[1] - 3.0 * analyze.PIXELS_PER_SECOND) <= 1


def test_lowest_pitch_is_the_bottom_row():
    low = analyze.compute_cqt_image(tone(55.0, 2.0, analyze.ANALYSIS_SAMPLE_RATE), 2.0)
    high = analyze.compute_cqt_image(tone(2093.0, 2.0, analyze.ANALYSIS_SAMPLE_RATE), 2.0)
    assert low.mean(axis=1).argmax() > high.mean(axis=1).argmax()


def test_tiles_and_manifest(tmp_path):
    image = np.zeros((264, 2400 + 400), dtype=np.uint8)
    names = analyze.write_tiles(image, tmp_path, 70.0)
    assert names == ["cqt-000.png", "cqt-001.png"]
    manifest = json.loads((tmp_path / "cqt.json").read_text(encoding="utf-8"))
    assert manifest["pixelsPerSecond"] == 40 and manifest["tileSeconds"] == 60
    assert manifest["minPitch"] == 21 and manifest["maxPitch"] == 108 and manifest["binsPerSemitone"] == 3


def test_mono_samples_are_resampled(tmp_path):
    path = tmp_path / "a.wav"
    soundfile.write(path, np.stack([tone(440, 1.0)] * 2, axis=1), 22050)
    samples = analyze.load_mono_samples(path)
    assert abs(len(samples) - analyze.ANALYSIS_SAMPLE_RATE) <= 2
