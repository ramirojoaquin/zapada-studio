"""Folds of "others" into an SW track: the summed gain is measured before the reduction that avoids
clipping."""
import numpy as np
import pytest

from zapada.separation import curation


def tone(amplitude: float, seconds: float = 1.0, frequency: float = 220.0) -> np.ndarray:
    time = np.arange(int(44100 * seconds)) / 44100
    mono = (amplitude * np.sin(2 * np.pi * frequency * time)).astype(np.float32)
    return np.stack([mono, mono], axis=1)


def test_folding_the_same_signal_adds_six_db_without_lowering():
    base = tone(0.2)
    summed, levels = curation.fold_into(base, [tone(0.2)])
    assert levels["delta_db"] == pytest.approx(6.02, abs=0.01)
    assert levels["after_db"] - levels["before_db"] == pytest.approx(levels["delta_db"], abs=0.01)
    assert levels["gain_db"] == 0.0
    assert np.allclose(summed, base * 2)


def test_the_anti_clip_lowering_does_not_change_the_summed_gain():
    base = tone(0.6)
    summed, levels = curation.fold_into(base, [tone(0.6)])
    assert levels["delta_db"] == pytest.approx(6.02, abs=0.01)
    assert levels["gain_db"] == pytest.approx(20 * np.log10(curation.FOLD_CEILING / 1.2), abs=0.01)
    assert float(np.abs(summed).max()) == pytest.approx(curation.FOLD_CEILING, abs=1e-3)


def test_a_shorter_head_is_added_only_where_it_exists_and_the_base_is_not_touched():
    base = tone(0.1, seconds=2.0)
    original = base.copy()
    summed, _ = curation.fold_into(base, [tone(0.1, seconds=1.0)])
    assert np.array_equal(base, original)
    assert np.allclose(summed[44100:], base[44100:])
