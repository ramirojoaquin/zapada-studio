"""Audio cleaning without AI with synthetic signals: 50 and 60 Hz hum, clicks, noise and the useful signal (COMP-21)."""
from __future__ import annotations

import numpy as np
import pytest

from zapada.audio.clean_audio import (
    CleanOptions,
    band_level_db,
    clean_audio,
    detect_mains,
    measure_spectrum,
    noise_floor_db,
    remove_clicks,
    remove_hum,
)

RATE = 22050
SECONDS = 6


def tone(frequency: float, amplitude: float, seconds: float = SECONDS) -> np.ndarray:
    times = np.arange(int(RATE * seconds)) / RATE
    return amplitude * np.sin(2 * np.pi * frequency * times)


def melody() -> np.ndarray:
    """A useful signal without jumps: 0.4 s notes with an envelope and 0.1 s of silence between them, far from 50 and
    60 Hz and their harmonics (from 330 to 1200 Hz)."""
    notes = []
    for frequency in (330.0, 440.0, 523.25, 659.25, 880.0, 1174.66) * 2:
        envelope = np.hanning(int(RATE * 0.4))
        notes.append(np.concatenate([tone(frequency, 0.25, 0.4) * envelope, np.zeros(int(RATE * 0.1))]))
    return np.concatenate(notes)[: RATE * SECONDS]


def stereo(channel: np.ndarray) -> np.ndarray:
    return np.stack([channel, channel * 0.9], axis=1).astype(np.float32)


def with_hum(base: np.ndarray, mains: float) -> np.ndarray:
    hum = sum(tone(mains * harmonic, 0.08 / harmonic) for harmonic in (1, 2, 3, 4))
    return base + hum


@pytest.mark.parametrize("mains", [50.0, 60.0])
def test_the_hum_is_detected_and_attenuated_with_its_harmonics(mains):
    audio = stereo(with_hum(melody(), mains))
    assert detect_mains(measure_spectrum(audio, RATE)) == mains
    cleaned = remove_hum(audio, RATE, mains)
    for harmonic in (1, 2, 3):
        before = band_level_db(measure_spectrum(audio, RATE), mains * harmonic)
        after = band_level_db(measure_spectrum(cleaned, RATE), mains * harmonic)
        assert before - after > 20.0, (harmonic, before, after)


def test_there_is_no_hum_in_clean_music():
    assert detect_mains(measure_spectrum(stereo(melody()), RATE)) == 0.0


@pytest.mark.parametrize("mains", [50.0, 60.0])
def test_the_useful_signal_survives_the_hum_removal(mains):
    base = stereo(melody())
    cleaned = remove_hum(stereo(with_hum(melody(), mains)), RATE, mains)
    for frequency in (330.0, 659.25, 1174.66):
        assert abs(band_level_db(measure_spectrum(cleaned, RATE), frequency, 3.0)
                   - band_level_db(measure_spectrum(base, RATE), frequency, 3.0)) < 1.0


def test_the_clicks_are_removed_and_the_music_is_kept():
    base = stereo(melody())
    noisy = base.copy()
    positions = [RATE // 2, RATE * 2, RATE * 4 + 7]
    for position in positions:
        noisy[position, :] += 0.9
        noisy[position + 1, :] -= 0.6
    cleaned, count = remove_clicks(noisy, RATE)
    assert count >= len(positions)
    for position in positions:
        assert np.abs(cleaned[position - 3: position + 4] - base[position - 3: position + 4]).max() < 0.05
    untouched = np.ones(len(base), dtype=bool)
    for position in positions:
        untouched[position - 8: position + 9] = False
    assert np.array_equal(cleaned[untouched], noisy[untouched])


def test_the_clean_music_has_no_clicks():
    cleaned, count = remove_clicks(stereo(melody()), RATE)
    assert count == 0 and np.array_equal(cleaned, stereo(melody()))


def test_the_full_cleaning_improves_the_levels_and_reports_them():
    generator = np.random.default_rng(7)
    audio = stereo(with_hum(melody(), 50.0) + generator.normal(0.0, 0.01, RATE * SECONDS))
    audio[RATE, :] += 0.8
    cleaned, report = clean_audio(audio, RATE, CleanOptions())
    assert report.hum_hz == 50.0 and report.hum_before_db - report.hum_after_db > 15.0
    assert report.clicks_removed >= 1
    assert report.noise_floor_before_db - report.noise_floor_after_db > 3.0
    assert noise_floor_db(cleaned, RATE) < noise_floor_db(audio, RATE)
    assert cleaned.shape == audio.shape and cleaned.dtype == np.float32
    assert np.abs(cleaned).max() <= 1.0
    assert abs(band_level_db(measure_spectrum(cleaned, RATE), 440.0, 3.0)
               - band_level_db(measure_spectrum(audio, RATE), 440.0, 3.0)) < 3.0


def test_each_stage_can_be_turned_off():
    audio = stereo(with_hum(melody(), 60.0))
    options = CleanOptions(is_hum_removed=False, is_noise_reduced=False, are_clicks_removed=False)
    cleaned, report = clean_audio(audio, RATE, options)
    assert np.array_equal(cleaned, audio) and report.hum_hz == 0.0 and report.clicks_removed == 0


def test_the_progress_goes_up_to_1():
    fractions: list[float] = []
    options = CleanOptions(is_noise_reduced=False)
    clean_audio(stereo(melody()), RATE, options, fractions.append)
    assert fractions == sorted(fractions) and fractions[-1] == 1.0
