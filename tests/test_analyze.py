import json

import numpy as np
import soundfile

from zapada.audio import analyze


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


def test_blocked_cqt_matches_a_single_pass_and_reports_each_block():
    rate = analyze.ANALYSIS_SAMPLE_RATE
    seconds = analyze.BLOCK_SECONDS * 2 + 7
    rng = np.random.default_rng(3)
    samples = (tone(330.0, seconds, rate) + 0.05 * rng.standard_normal(seconds * rate)).astype(np.float32)
    reported: list[tuple[int, int]] = []
    blocked = analyze.compute_blocked_magnitude(samples, on_block=lambda done, total: reported.append((done, total)))
    single = analyze.compute_cqt_magnitude(samples)
    assert blocked.shape == single.shape
    loudest = single.max()
    in_range = single > loudest * 10 ** (-analyze.DYNAMIC_RANGE_DB / 20)
    difference_db = np.abs(20 * np.log10(blocked[in_range] / single[in_range]))
    assert difference_db.max() < 0.05
    assert reported == [(1, 3), (2, 3), (3, 3)]


def test_a_shorter_analysis_deletes_the_tiles_it_no_longer_names(tmp_path):
    analyze.write_tiles(np.zeros((264, 2400 * 2 + 10), dtype=np.uint8), tmp_path, 125.0)
    assert (tmp_path / "cqt-002.png").is_file()
    names = analyze.write_tiles(np.zeros((264, 100), dtype=np.uint8), tmp_path, 2.5)
    assert names == ["cqt-000.png"]
    assert sorted(path.name for path in tmp_path.glob("cqt-*.png")) == ["cqt-000.png"]


def test_the_source_of_a_track_goes_into_the_index(tmp_path):
    source = {"source": "stems/bass.flac", "source_size": 10, "source_mtime_ns": 5}
    analyze.write_tiles(np.zeros((264, 100), dtype=np.uint8), tmp_path, 2.5, source=source)
    manifest = json.loads((tmp_path / "cqt.json").read_text(encoding="utf-8"))
    assert {key: manifest[key] for key in source} == source
