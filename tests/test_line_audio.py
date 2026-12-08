"""Audio de cada línea por máscara armónica (zapada.transcription.line_audio)."""
import numpy as np

from zapada.transcription.line_audio import CLEAN_CONFLICT_SHARE, is_clean_line, separate_lines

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
