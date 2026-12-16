"""Audio of each line by harmonic mask (zapada.transcription.line_audio)."""
import numpy as np

from zapada.transcription import line_audio
from zapada.transcription.line_audio import CLEAN_CONFLICT_SHARE, build_line_combs, is_clean_line, separate_lines

SAMPLE_RATE = 22050


def tone(pitch: int, seconds: float) -> np.ndarray:
    times = np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    f0 = 440.0 * 2 ** ((pitch - 69) / 12)
    return sum(np.sin(2 * np.pi * f0 * harmonic * times) / harmonic for harmonic in range(1, 6)).astype(np.float32)


def test_two_distant_lines_separate_and_add_up():
    high, low = tone(72, 2.0), tone(55, 2.0)
    audio = np.stack([high + low, high + low], axis=1)
    notes = [{"pitch": 72, "start": 0.0, "end": 2.0}, {"pitch": 55, "start": 0.0, "end": 2.0}]
    separated = separate_lines(audio, SAMPLE_RATE, notes, [1, 2], 2)
    middle = slice(SAMPLE_RATE // 2, 3 * SAMPLE_RATE // 2)
    for estimate, reference in zip(separated.lines, (high, low), strict=True):
        error = np.sum((estimate[middle, 0] - reference[middle]) ** 2)
        assert 10 * np.log10(np.sum(reference[middle] ** 2) / error) > 10
    total = sum(separated.lines) + separated.residual
    assert np.allclose(total[middle], audio[middle], atol=1e-3)
    assert all(is_clean_line(share) for share in separated.conflict_shares)


def test_unison_lines_are_not_clean():
    audio = np.stack([tone(64, 1.0)] * 2, axis=1)
    notes = [{"pitch": 64, "start": 0.0, "end": 1.0}, {"pitch": 64, "start": 0.0, "end": 1.0}]
    separated = separate_lines(audio, SAMPLE_RATE, notes, [1, 2], 2)
    assert min(separated.conflict_shares) > CLEAN_CONFLICT_SHARE


def random_section(seed: int, seconds: float, line_count: int) -> tuple[np.ndarray, list[dict], list[int]]:
    generator = np.random.default_rng(seed)
    audio = (generator.normal(0.0, 0.05, (int(seconds * SAMPLE_RATE), 2))).astype(np.float32)
    notes, lines = [], []
    for _ in range(30):
        start = float(generator.uniform(-0.2, seconds))
        notes.append({"pitch": int(generator.integers(40, 85)), "start": start,
                      "end": start + float(generator.uniform(0.0, 1.0))})
        lines.append(int(generator.integers(1, line_count + 1)))
    return audio, notes, lines


def test_block_weights_do_not_depend_on_the_block():
    _, notes, lines = random_section(11, 4.0, 3)
    frame_count = 1 + int(4.0 * SAMPLE_RATE) // line_audio.HOP
    combs = build_line_combs(notes, lines, 3, frame_count, SAMPLE_RATE)
    whole = combs.block_weights(slice(0, frame_count))
    assert whole.shape == (3, line_audio.FFT_SIZE // 2 + 1, frame_count) and whole.any()
    pieces = [combs.block_weights(slice(start, min(frame_count, start + 7))) for start in range(0, frame_count, 7)]
    assert np.array_equal(np.concatenate(pieces, axis=2), whole)
    for line in range(3):
        assert np.array_equal(combs.line_block_weights(line, slice(5, 60)), whole[line, :, 5:60])


def test_the_lines_do_not_depend_on_the_block_size(monkeypatch):
    audio, notes, lines = random_section(13, 3.0, 3)
    monkeypatch.setattr(line_audio, "BLOCK_FRAMES", 5)
    small = separate_lines(audio, SAMPLE_RATE, notes, lines, 3)
    monkeypatch.setattr(line_audio, "BLOCK_FRAMES", 10_000)
    whole = separate_lines(audio, SAMPLE_RATE, notes, lines, 3)
    assert all(np.array_equal(a, b) for a, b in zip(small.lines, whole.lines, strict=True))
    assert np.array_equal(small.residual, whole.residual)
    assert small.conflict_shares == whole.conflict_shares
