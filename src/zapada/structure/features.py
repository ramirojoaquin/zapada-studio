"""Rasgos del audio por compás para la estructura: croma y timbre (MFCC) y la grilla de compases.

Los compases salen del mapa de tempo de la partitura (`score/<fuente>.tempo.json`, que arma Beat This!) si la obra lo
tiene; si no, de un seguimiento de pulso propio con compases de 4 pulsos y, sin pulso fiable, de compases fijos de
`FALLBACK_BAR_SECONDS`.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np

SAMPLE_RATE = 11025
HOP_LENGTH = 512
MFCC_COUNT = 13
BEATS_PER_BAR = 4
MIN_BEATS = 16
FALLBACK_BAR_SECONDS = 2.0
# Peso del timbre frente al croma en el rasgo de cada compás (el croma es la armonía; el timbre separa, por ejemplo,
# una estrofa a voz y guitarra de un estribillo con toda la banda).
TIMBRE_WEIGHT = 0.6
# Un pulso es fiable si su intervalo varía menos de esto (desvío sobre media) y empieza y termina cerca de los extremos.
MAX_INTERVAL_VARIATION = 0.12
MAX_EDGE_GAP_SECONDS = 6.0


@dataclass(frozen=True)
class BarFeatures:
    """Compases (tiempos de inicio, con el final de la canción al último) y un rasgo normalizado por compás."""

    bar_times: np.ndarray
    features: np.ndarray
    energy: np.ndarray
    is_tempo_map: bool

    @property
    def bar_count(self) -> int:
        return len(self.bar_times) - 1


def read_audio(audio_file: Path) -> tuple[np.ndarray, float]:
    """Audio mono a SAMPLE_RATE y su duración en segundos."""
    samples, _ = librosa.load(str(audio_file), sr=SAMPLE_RATE, mono=True)
    return samples, len(samples) / SAMPLE_RATE


def is_beat_grid_reliable(beat_times: np.ndarray, duration: float) -> bool:
    """Si el seguimiento de pulso sirve para armar compases: suficientes pulsos, repartidos por toda la canción y de
    intervalo parejo (sin pulso audible el seguidor inventa tramos sueltos)."""
    if len(beat_times) < MIN_BEATS:
        return False
    intervals = np.diff(beat_times)
    is_regular = float(intervals.std() / intervals.mean()) <= MAX_INTERVAL_VARIATION
    is_covering = beat_times[0] <= MAX_EDGE_GAP_SECONDS and duration - beat_times[-1] <= MAX_EDGE_GAP_SECONDS
    return is_regular and is_covering


def estimate_bar_times(samples: np.ndarray, duration: float) -> np.ndarray:
    """Inicios de compás de un seguimiento de pulso propio: compases de 4 pulsos con el desfase que más fuerte suena;
    sin pulso fiable, compases fijos."""
    onset = librosa.onset.onset_strength(y=samples, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    _, beat_frames = librosa.beat.beat_track(onset_envelope=onset, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    beat_times = librosa.frames_to_time(beat_frames, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    if not is_beat_grid_reliable(beat_times, duration):
        return np.arange(0.0, duration, FALLBACK_BAR_SECONDS)
    strengths = onset[np.minimum(beat_frames, len(onset) - 1)]
    phase = int(np.argmax([strengths[offset::BEATS_PER_BAR].sum() for offset in range(BEATS_PER_BAR)]))
    return beat_times[phase::BEATS_PER_BAR]


def close_bar_grid(bar_times: np.ndarray, duration: float) -> np.ndarray:
    """La grilla que cubre toda la canción: arranca en 0 y termina en `duration`, con los compases dentro de ella."""
    inside = bar_times[(bar_times > 0.5) & (bar_times < duration - 0.5)]
    return np.concatenate([[0.0], inside, [duration]])


def compute_bar_features(samples: np.ndarray, duration: float, measure_times: np.ndarray) -> BarFeatures:
    """Croma y MFCC promediados por compás, normalizados; `measure_times` vacío usa el pulso propio."""
    is_tempo_map = len(measure_times) >= 4
    raw_times = measure_times if is_tempo_map else estimate_bar_times(samples, duration)
    bar_times = close_bar_grid(np.asarray(raw_times, dtype=np.float64), duration)
    chroma = librosa.feature.chroma_cqt(y=samples, sr=SAMPLE_RATE, hop_length=HOP_LENGTH)
    mfcc = librosa.feature.mfcc(y=samples, sr=SAMPLE_RATE, n_mfcc=MFCC_COUNT, hop_length=HOP_LENGTH)
    rms = librosa.feature.rms(y=samples, hop_length=HOP_LENGTH)[0]
    frame_count = chroma.shape[1]
    frames = np.minimum(librosa.time_to_frames(bar_times, sr=SAMPLE_RATE, hop_length=HOP_LENGTH), frame_count)
    bar_chroma, bar_timbre, bar_energy = [], [], []
    for first, last in itertools.pairwise(frames):
        last = max(last, first + 1)
        bar_chroma.append(chroma[:, first:last].mean(axis=1))
        bar_timbre.append(mfcc[1:, first:last].mean(axis=1))
        bar_energy.append(float(rms[first:last].mean()) if first < len(rms) else 0.0)
    chroma_matrix = normalize_rows(np.array(bar_chroma))
    timbre = np.array(bar_timbre)
    timbre = (timbre - timbre.mean(axis=0)) / (timbre.std(axis=0) + 1e-9)
    features = np.concatenate([chroma_matrix, TIMBRE_WEIGHT * normalize_rows(timbre)], axis=1)
    return BarFeatures(bar_times, normalize_rows(features), np.array(bar_energy), is_tempo_map)


def normalize_rows(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-9)
