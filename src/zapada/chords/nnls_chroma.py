"""NNLS Chroma: cromagrama de graves y agudos a partir de un audio, portado a NumPy.

Port a Python de NNLS Chroma (Vamp plugin) de Matthias Mauch, Centre for Digital Music, Queen Mary University of
London (https://github.com/c4dm/nnls-chroma, archivos NNLSBase.cpp, chromamethods.cpp y chromamethods.h).
Copyright 2008-2010 Matthias Mauch y QMUL. Este módulo deriva de ese código y, como él, se distribuye bajo la
GNU General Public License, versión 2 o posterior (GPL-2.0-or-later), compatible con la GPL-3.0-or-later del
proyecto. Referencia: M. Mauch y S. Dixon, "Approximate Note Transcription for the Improved Identification of
Difficult Chords", ISMIR 2010.

Cambios respecto del original: sin interfaz Vamp; la FFT, el núcleo log-frecuencia (matriz dispersa), la
afinación, el blanqueo espectral y el NNLS por cuadro se hacen con NumPy y SciPy en lotes; la afinación local usa
un filtro recursivo en vez de un bucle por cuadro. El preajuste es el de Chordino: sin normalizar el cromagrama,
afinación global, blanqueo 1, s = 0,7 y sin umbral de graves.

El audio se remuestrea a 11025 Hz; la ventana es de 16384 muestras (Hann) con un salto de 2048, como el original.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import numpy as np
from scipy import sparse
from scipy.optimize import nnls
from scipy.signal import lfilter, resample_poly

SAMPLE_RATE = 11025
BLOCK_SIZE = 16384
STEP_SIZE = 2048
# Bins por semitono, bins totales del espectro log-frecuencia y notas del diccionario (A0 a G#7).
BINS_PER_SEMITONE = 3
NOTE_BIN_COUNT = 256
NOTE_COUNT = 84
OVERSAMPLING = 80
SPECTRAL_SHAPE = 0.7
LOCAL_TUNING_RATIO = 0.997
# Con menos amplitud que esto en todo el espectro el cuadro cuenta como silencio.
SILENCE_FACTOR = 2.0 / 16384.0
# Notas cuyo espectro entra en la estimación de la afinación (las 54 más graves, como en el original).
TUNING_TONE_COUNT = 54
BATCH_FRAMES = 64
# Con una ventana de 1,5 s el cuadro "ve" un acorde nuevo antes de que empiece: se atrasa su sello de tiempo.
TIME_OFFSET_SAMPLES = BLOCK_SIZE // 3

# Ventana de los graves (primeras 37 notas, del original) y de los agudos (coseno elevado sobre las 84 notas).
BASS_WINDOW = np.zeros(NOTE_COUNT)
BASS_WINDOW[:37] = (
    0.001769, 0.015848, 0.043608, 0.084265, 0.136670, 0.199341, 0.270509, 0.348162, 0.430105, 0.514023, 0.597545,
    0.678311, 0.754038, 0.822586, 0.882019, 0.930656, 0.967124, 0.990393, 0.999803, 0.995091, 0.976388, 0.944223,
    0.899505, 0.843498, 0.777785, 0.704222, 0.624888, 0.542025, 0.457975, 0.375112, 0.295778, 0.222215, 0.156502,
    0.100495, 0.055777, 0.023612, 0.004909,
)
TREBLE_WINDOW = 0.5 - 0.5 * np.cos(2 * np.pi * (np.arange(NOTE_COUNT) + 0.5) / NOTE_COUNT)


def _cosine_pulse(x: np.ndarray, centre: np.ndarray | float, width: float) -> np.ndarray:
    inside = np.abs(x - centre) <= 0.5 * width
    return np.where(inside, np.cos((x - centre) * 2 * np.pi / width) * 0.5 + 0.5, 0.0)


def _note_frequencies() -> np.ndarray:
    """Frecuencias de los 256 bins log-frecuencia: 3 por semitono desde un semitono bajo A0, más 1 de cierre."""
    min_midi = 21 - 1
    max_midi = 21 + 7 * 12
    bins = [440 * 2 ** (0.083333333333 * (midi + step / BINS_PER_SEMITONE - 69))
            for midi in range(min_midi, max_midi) for step in range(BINS_PER_SEMITONE)]
    bins.append(440 * 2 ** (0.083333 * (max_midi - 69)))
    return np.asarray(bins)


@cache
def log_frequency_kernel() -> sparse.csr_matrix:
    """Matriz (256 x 8192) que lleva la magnitud de la FFT al espectro log-frecuencia (logFreqMatrix del original)."""
    fft_count = BLOCK_SIZE // 2
    step = SAMPLE_RATE / BLOCK_SIZE
    fft_frequencies = np.arange(fft_count) * step
    fft_width = SAMPLE_RATE * 2.0 / BLOCK_SIZE
    oversampled = np.arange(OVERSAMPLING * fft_count) * (step / OVERSAMPLING)
    offsets = np.arange(2 * OVERSAMPLING)
    fft_activation = _cosine_pulse(oversampled[:2 * OVERSAMPLING], fft_frequencies[1], fft_width)
    rows: list[np.ndarray] = []
    columns: list[np.ndarray] = []
    values: list[np.ndarray] = []
    for note_index, centre in enumerate(_note_frequencies()):
        low = centre * 2 ** (-0.084 * 2) - fft_width
        high = centre * 2 ** 0.084 + fft_width
        candidates = np.nonzero((fft_frequencies > low) & (fft_frequencies < high) & (np.arange(fft_count) >= 1))[0]
        if len(candidates) == 0:
            continue
        positions = (OVERSAMPLING * candidates - OVERSAMPLING)[:, None] + offsets[None, :]
        frequencies = oversampled[positions]
        with np.errstate(divide="ignore", invalid="ignore"):
            warped = -BINS_PER_SEMITONE * 12 * (np.log2(centre) - np.log2(frequencies))
            pulse = _cosine_pulse(warped, 0.0, 2.0)
            scaled = np.where(frequencies > 0, pulse / (np.log(2.0) / (BINS_PER_SEMITONE * 12) * frequencies), 0.0)
        weights = (scaled * fft_activation[None, :]).sum(axis=1)
        keep = weights > 0
        rows.append(np.full(int(keep.sum()), note_index))
        columns.append(candidates[keep])
        values.append(weights[keep])
    return sparse.csr_matrix((np.concatenate(values), (np.concatenate(rows), np.concatenate(columns))),
                             shape=(NOTE_BIN_COUNT, fft_count))


@cache
def note_dictionary() -> np.ndarray:
    """Matriz (256 x 84): el espectro log-frecuencia de cada nota con 20 armónicos que decaen con s = 0,7."""
    dictionary = np.zeros((NOTE_BIN_COUNT, NOTE_COUNT))
    bins = np.arange(NOTE_BIN_COUNT) + 1.0
    for note in range(NOTE_COUNT):
        for harmonic in range(1, 21):
            centre = (note + 1) * BINS_PER_SEMITONE + 1 + BINS_PER_SEMITONE * 12 * np.log2(harmonic)
            amplitude = SPECTRAL_SHAPE ** (harmonic - 1)
            near = np.abs(bins - centre) < 2
            dictionary[near, note] += _cosine_pulse(bins[near], centre, float(BINS_PER_SEMITONE)) * amplitude
    return dictionary


@cache
def whitening_matrix() -> np.ndarray:
    """Matriz (256 x 256) del promedio móvil de media octava (ventana de Hamming de 19 bins), con los bordes
    repetidos como la convolución especial del original."""
    length = BINS_PER_SEMITONE * 6 + 1
    window = 0.54 - 0.46 * np.cos(2 * np.pi * np.arange(length) / (length - 1))
    window /= window.sum()
    half = length // 2
    matrix = np.zeros((NOTE_BIN_COUNT, NOTE_BIN_COUNT))
    for index in range(NOTE_BIN_COUNT):
        for offset in range(-half, half + 1):
            source = min(max(index + offset, half), NOTE_BIN_COUNT - 1 - half)
            matrix[index, source] += window[offset + half]
    return matrix


def tuning_phases() -> tuple[np.ndarray, np.ndarray]:
    angles = 2 * np.pi * np.arange(BINS_PER_SEMITONE) / BINS_PER_SEMITONE
    return np.cos(angles), np.sin(angles)


@dataclass(frozen=True)
class NnlsChroma:
    """Cromagrama por cuadro: 12 clases de altura de graves y 12 de agudos (A = 0), y el tiempo de cada cuadro."""

    times: np.ndarray
    bass: np.ndarray
    treble: np.ndarray
    tuning_hz: float


def resample_audio(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Mono a SAMPLE_RATE."""
    mono = samples.mean(axis=1) if samples.ndim == 2 else samples
    if sample_rate == SAMPLE_RATE:
        return np.asarray(mono, dtype=np.float32)
    divisor = int(np.gcd(sample_rate, SAMPLE_RATE))
    return resample_poly(mono, SAMPLE_RATE // divisor, sample_rate // divisor).astype(np.float32)


def log_frequency_spectrogram(audio: np.ndarray) -> np.ndarray:
    """Espectro log-frecuencia (cuadros x 256) con los cuadros centrados cada STEP_SIZE muestras."""
    frame_count = max(1, int(np.ceil(len(audio) / STEP_SIZE)))
    padded = np.concatenate([np.zeros(BLOCK_SIZE // 2, dtype=np.float32), audio,
                             np.zeros(BLOCK_SIZE + STEP_SIZE, dtype=np.float32)])
    window = np.hanning(BLOCK_SIZE + 1)[:-1].astype(np.float32)
    kernel = log_frequency_kernel()
    spectrogram = np.zeros((frame_count, NOTE_BIN_COUNT))
    for first in range(0, frame_count, BATCH_FRAMES):
        count = min(BATCH_FRAMES, frame_count - first)
        starts = (first + np.arange(count)) * STEP_SIZE
        frames = padded[starts[:, None] + np.arange(BLOCK_SIZE)[None, :]] * window
        magnitude = np.abs(np.fft.rfft(frames, axis=1))[:, :BLOCK_SIZE // 2]
        np.minimum(magnitude, BLOCK_SIZE, out=magnitude)
        silent = magnitude.max(axis=1) < BLOCK_SIZE * SILENCE_FACTOR
        magnitude[silent] = 0
        spectrogram[first:first + count] = (kernel @ magnitude.T).T
    return spectrogram


def estimate_tuning(spectrogram: np.ndarray, is_local: bool = False) -> tuple[np.ndarray, float]:
    """Afinación de cada cuadro como fracción de semitono (-0,5 a 0,5) y la global en Hz.

    La global es el ángulo de la media de las 3 fases de los bins por semitono; la local la suaviza con el filtro
    recursivo del original (razón 0,997 aplicada una vez por cada una de las 54 notas graves)."""
    cosines, sines = tuning_phases()
    tones = spectrogram[:, :TUNING_TONE_COUNT * BINS_PER_SEMITONE].reshape(len(spectrogram), TUNING_TONE_COUNT,
                                                                          BINS_PER_SEMITONE)
    mean_phases = tones.sum(axis=1).mean(axis=0)
    global_angle = np.arctan2((mean_phases * sines).sum(), (mean_phases * cosines).sum())
    tuning_hz = float(440 * 2 ** (global_angle / (24 * np.pi)))
    if not is_local:
        return np.full(len(spectrogram), global_angle / (2 * np.pi)), tuning_hz
    decay = LOCAL_TUNING_RATIO ** TUNING_TONE_COUNT
    powers = LOCAL_TUNING_RATIO ** (TUNING_TONE_COUNT - 1 - np.arange(TUNING_TONE_COUNT))
    drive = np.einsum("fkb,k->fb", tones, powers) * (1 - LOCAL_TUNING_RATIO)
    smoothed = lfilter([1.0], [1.0, -decay], drive, axis=0)
    angles = np.arctan2(smoothed @ sines, smoothed @ cosines)
    return angles / (2 * np.pi), tuning_hz


def tune_and_whiten(spectrogram: np.ndarray, tuning: np.ndarray, whitening: float = 1.0) -> np.ndarray:
    """Interpola el espectro a la afinación estimada y le resta la media móvil de media octava dividiendo por su
    desvío (blanqueo)."""
    scaled = tuning * BINS_PER_SEMITONE
    shifts = np.floor(scaled).astype(int)
    fractions = scaled - shifts
    tuned = np.zeros_like(spectrogram)
    inner = np.arange(2, NOTE_BIN_COUNT - 3)
    rows = np.arange(len(spectrogram))[:, None]
    low = spectrogram[rows, inner[None, :] + shifts[:, None]]
    high = spectrogram[rows, inner[None, :] + shifts[:, None] + 1]
    tuned[:, inner] = low * (1 - fractions[:, None]) + high * fractions[:, None]
    matrix = whitening_matrix()
    mean = tuned @ matrix.T
    centred = tuned - mean
    deviation = np.sqrt(np.maximum((centred ** 2) @ matrix.T, 0.0))
    with np.errstate(divide="ignore", invalid="ignore"):
        scaled_value = np.where(centred > 0, centred / np.power(deviation, whitening), 0.0)
    return np.where(deviation > 0, scaled_value, tuned)


def solve_note_activations(whitened: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Cromagrama de graves y de agudos de cada cuadro: NNLS contra el diccionario de notas, con las activaciones
    plegadas a clases de altura y ponderadas por las ventanas de graves y de agudos."""
    dictionary = note_dictionary()
    note_bins = np.arange(BINS_PER_SEMITONE // 2 + 2, NOTE_BIN_COUNT - BINS_PER_SEMITONE // 2, BINS_PER_SEMITONE)
    classes = np.arange(NOTE_COUNT) % 12
    bass = np.zeros((len(whitened), 12))
    treble = np.zeros((len(whitened), 12))
    for frame, spectrum in enumerate(whitened):
        if not np.any(spectrum > 0):
            continue
        support = np.array([spectrum[note_bin - 1:note_bin + 2].sum() > 0 for note_bin in note_bins])
        indices = np.nonzero(support)[0]
        activations, _ = nnls(dictionary[:, indices], spectrum, maxiter=50 * len(indices) + 100)
        np.add.at(bass[frame], classes[indices], activations * BASS_WINDOW[indices])
        np.add.at(treble[frame], classes[indices], activations * TREBLE_WINDOW[indices])
    return bass, treble


def compute_nnls_chroma(samples: np.ndarray, sample_rate: int, is_local_tuning: bool = False,
                        whitening: float = 1.0) -> NnlsChroma:
    """El cromagrama NNLS de un audio (muestras mono o estéreo)."""
    audio = resample_audio(samples, sample_rate)
    spectrogram = log_frequency_spectrogram(audio)
    tuning, tuning_hz = estimate_tuning(spectrogram, is_local_tuning)
    whitened = tune_and_whiten(spectrogram, tuning, whitening)
    bass, treble = solve_note_activations(whitened)
    times = (np.arange(len(spectrogram)) * STEP_SIZE + TIME_OFFSET_SAMPLES) / SAMPLE_RATE
    return NnlsChroma(times, bass, treble, tuning_hz)
