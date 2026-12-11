"""Audio cleaning without AI (COMP-21): 50 or 60 Hz mains hum with its harmonics, background noise with a spectral gate
(noisereduce, MIT) and clicks. It is pure signal processing (numpy and scipy), without Qt or files: the `clean-audio`
step (zapada.works.clean_audio) runs it and writes the output separately, never touching the original.

The audio is (samples, channels) in float32. Each stage can be turned off with `CleanOptions`."""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from scipy import signal
from scipy.ndimage import binary_dilation

logger = logging.getLogger(__name__)

MAINS_FREQUENCIES = (50.0, 60.0)
# How much the hum stands out from its surroundings (dB) to take it as hum and not as music.
HUM_DETECTION_DB = 12.0
HUM_NOTCH_Q = 40.0
MAX_HUM_HARMONICS = 8
HUM_WINDOW_SECONDS = 4.0
# Spectral gate: how much of the estimated noise is subtracted (1 = all) and the mask floor.
DEFAULT_NOISE_REDUCTION = 0.85
# Clicks: a residual (each sample against the average of its neighbors) more than CLICK_THRESHOLD times the residual's
# robust deviation, in stretches of at most CLICK_MAX_SECONDS (longer is already part of the music, like a cymbal's
# attack).
CLICK_THRESHOLD = 12.0
CLICK_MAX_SECONDS = 0.002
# Absolute floor (fraction of full scale): in very smooth signals the robust deviation is 0 and everything would be a
# click.
CLICK_MIN_LEVEL = 0.05
CLICK_MARGIN_SAMPLES = 2
# Noise profile: the calmest 10 % of 50 ms frames.
NOISE_PROFILE_FRACTION = 0.1
NOISE_FRAME_SECONDS = 0.05
# Smoothing of the mask in frequency: the factory one (500 Hz) eats the isolated notes of sparse music.
NOISE_SMOOTH_HZ = 100
LEVEL_FLOOR_DB = -120.0


@dataclass(frozen=True)
class CleanOptions:
    """What is cleaned and how much. `mains_hz` at 0 detects whether there is hum and from which mains."""

    is_hum_removed: bool = True
    is_noise_reduced: bool = True
    are_clicks_removed: bool = True
    mains_hz: float = 0.0
    noise_reduction: float = DEFAULT_NOISE_REDUCTION


@dataclass(frozen=True)
class CleanReport:
    """What was done and what was measured, before and after (in dB; the noise floor is the level of the calmest
    stretches)."""

    hum_hz: float
    hum_before_db: float
    hum_after_db: float
    clicks_removed: int
    noise_floor_before_db: float
    noise_floor_after_db: float


def to_db(value: float) -> float:
    return max(20.0 * float(np.log10(max(value, 1e-9))), LEVEL_FLOOR_DB)


def noise_floor_db(audio: np.ndarray, rate: int, frame_seconds: float = NOISE_FRAME_SECONDS) -> float:
    """The level (RMS, dB) of the calmest stretches: the tenth percentile of the energy per frame."""
    mono = audio.mean(axis=1)
    size = max(int(rate * frame_seconds), 1)
    frames = len(mono) // size
    if frames == 0:
        return to_db(float(np.sqrt(np.mean(mono ** 2))) if len(mono) else 0.0)
    energy = np.sqrt(np.mean(mono[: frames * size].reshape(frames, size) ** 2, axis=1))
    return to_db(float(np.percentile(energy, 10)))


@dataclass(frozen=True, slots=True)
class Spectrum:
    """Power spectrum of the mono mix, measured once with a long Welch window and read by every hum measurement."""

    frequencies: np.ndarray
    power: np.ndarray


def measure_spectrum(audio: np.ndarray, rate: int) -> Spectrum:
    mono = audio.mean(axis=1)
    size = int(min(len(mono), rate * HUM_WINDOW_SECONDS))
    frequencies, power = signal.welch(mono, rate, nperseg=max(size, 256), window="hann")
    return Spectrum(frequencies, power)


def band_level_db(spectrum: Spectrum, frequency: float, half_width_hz: float = 1.0) -> float:
    """The level (dB) of a narrow band around `frequency`."""
    freqs, power = spectrum.frequencies, spectrum.power
    selected = (freqs >= frequency - half_width_hz) & (freqs <= frequency + half_width_hz)
    if not selected.any():
        return LEVEL_FLOOR_DB
    return to_db(float(np.sqrt(power[selected].sum() * (freqs[1] - freqs[0]))))


def hum_prominence_db(spectrum: Spectrum, frequency: float) -> float:
    """How much the `frequency` band stands out (dB) from the neighboring bands, 4 to 12 Hz on each side."""
    freqs, power = spectrum.frequencies, spectrum.power
    distance = np.abs(freqs - frequency)
    center = distance <= max(1.0, freqs[1] - freqs[0])
    sides = (distance >= 4.0) & (distance <= 12.0)
    if not center.any() or not sides.any():
        return 0.0
    return 10.0 * float(np.log10(max(float(power[center].max()), 1e-18) / max(float(np.median(power[sides])), 1e-18)))


def detect_mains(spectrum: Spectrum) -> float:
    """50 or 60 Hz if one clearly stands out from its surroundings; 0 if there is no hum."""
    best, best_db = 0.0, HUM_DETECTION_DB
    for frequency in MAINS_FREQUENCIES:
        prominence = hum_prominence_db(spectrum, frequency)
        if prominence > best_db:
            best, best_db = frequency, prominence
    return best


def remove_hum(audio: np.ndarray, rate: int, mains_hz: float) -> np.ndarray:
    """Notch filters (zero phase) at the mains frequency and at each harmonic below Nyquist."""
    cleaned = audio.astype(np.float64)
    nyquist = rate / 2
    for harmonic in range(1, MAX_HUM_HARMONICS + 1):
        frequency = mains_hz * harmonic
        if frequency >= nyquist * 0.98:
            break
        numerator, denominator = signal.iirnotch(frequency, HUM_NOTCH_Q, fs=rate)
        cleaned = signal.filtfilt(numerator, denominator, cleaned, axis=0)
    return cleaned.astype(np.float32)


def find_click_mask(channel: np.ndarray, rate: int) -> np.ndarray:
    """The samples of a channel's clicks: residual peaks against their neighbors, short and well above the noise."""
    residual = np.zeros(len(channel))
    residual[1:-1] = channel[1:-1] - (channel[:-2] + channel[2:]) / 2
    deviation = float(np.median(np.abs(residual))) / 0.6745
    is_peak = np.abs(residual) > max(CLICK_THRESHOLD * deviation, CLICK_MIN_LEVEL)
    longest = max(int(rate * CLICK_MAX_SECONDS), 1)
    labels = np.flatnonzero(np.diff(np.concatenate(([0], is_peak.astype(np.int8), [0]))))
    mask = np.zeros(len(channel), dtype=bool)
    for start, end in zip(labels[::2], labels[1::2], strict=True):
        if end - start <= longest:
            mask[start:end] = True
    return binary_dilation(mask, iterations=CLICK_MARGIN_SAMPLES) if mask.any() else mask


def remove_clicks(audio: np.ndarray, rate: int) -> tuple[np.ndarray, int]:
    """Repairs each click with a straight line between the healthy samples on its sides; returns the audio and how many
    clicks."""
    cleaned = audio.copy()
    count = 0
    for index in range(audio.shape[1]):
        mask = find_click_mask(audio[:, index], rate)
        if not mask.any():
            continue
        good = np.flatnonzero(~mask)
        cleaned[mask, index] = np.interp(np.flatnonzero(mask), good, audio[good, index])
        count += int(np.count_nonzero(np.diff(np.concatenate(([0], mask.astype(np.int8)))) == 1))
    return cleaned, count


def quietest_segment(channel: np.ndarray, rate: int, fraction: float = NOISE_PROFILE_FRACTION) -> np.ndarray:
    """The calmest frames of the channel, together: the background noise without the music (the profile the gate asks
    for)."""
    size = max(int(rate * NOISE_FRAME_SECONDS), 1)
    frames = len(channel) // size
    if frames < 4:
        return channel
    blocks = channel[: frames * size].reshape(frames, size)
    energy = np.sqrt(np.mean(blocks ** 2, axis=1))
    count = max(int(frames * fraction), 2)
    return blocks[np.argsort(energy)[:count]].reshape(-1)


def reduce_noise(audio: np.ndarray, rate: int, amount: float = DEFAULT_NOISE_REDUCTION) -> np.ndarray:
    """Spectral gate (noisereduce) per channel. The noise profile comes from the calmest stretches of the signal
    itself, so a sustained note is not taken for noise; without calm stretches, the profile is the whole signal and
    the gate is more aggressive with what is stable."""
    import noisereduce

    channels = [noisereduce.reduce_noise(y=audio[:, index], sr=rate, y_noise=quietest_segment(audio[:, index], rate),
                                         stationary=True, prop_decrease=amount, n_jobs=1,
                                         freq_mask_smooth_hz=NOISE_SMOOTH_HZ)
                for index in range(audio.shape[1])]
    return np.stack(channels, axis=1).astype(np.float32)


def clean_audio(audio: np.ndarray, rate: int, options: CleanOptions,
                report_progress: Callable[[float], None] | None = None) -> tuple[np.ndarray, CleanReport]:
    """Applies the chosen stages (hum, clicks and noise, in that order) and measures the before and the after.

    `report_progress(fraction)` reports progress from 0 to 1."""
    def advance(fraction: float) -> None:
        if report_progress is not None:
            report_progress(fraction)

    cleaned = audio.astype(np.float32)
    spectrum_before = measure_spectrum(cleaned, rate) if options.mains_hz or options.is_hum_removed else None
    mains = options.mains_hz or (detect_mains(spectrum_before) if options.is_hum_removed else 0.0)
    hum_before = band_level_db(spectrum_before, mains) if mains else LEVEL_FLOOR_DB
    floor_before = noise_floor_db(cleaned, rate)
    advance(0.1)
    if options.is_hum_removed and mains:
        cleaned = remove_hum(cleaned, rate, mains)
    advance(0.3)
    clicks = 0
    if options.are_clicks_removed:
        cleaned, clicks = remove_clicks(cleaned, rate)
    advance(0.5)
    if options.is_noise_reduced:
        cleaned = reduce_noise(cleaned, rate, options.noise_reduction)
    advance(0.95)
    peak = float(np.max(np.abs(cleaned))) if cleaned.size else 0.0
    if peak > 1.0:
        cleaned = cleaned / peak
    hum_after = band_level_db(measure_spectrum(cleaned, rate), mains) if mains else LEVEL_FLOOR_DB
    report = CleanReport(
        hum_hz=mains, hum_before_db=hum_before, hum_after_db=hum_after,
        clicks_removed=clicks, noise_floor_before_db=floor_before, noise_floor_after_db=noise_floor_db(cleaned, rate))
    advance(1.0)
    return cleaned, report
