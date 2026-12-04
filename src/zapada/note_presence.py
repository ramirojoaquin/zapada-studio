"""Umbral de presencia de las notas por pista (TRN-07): una nota solo existe donde su pista suena de verdad.

Los motores de notas encuentran notas donde la pista separada no suena: Basic Pitch normaliza cada ventana de 2 s,
así que en una pista casi muda lee el ruido y los artefactos de la separación como notas, y el modelo karaoke deja en
los coros un fantasma de la voz principal. Esto no se arregla en el motor sino mirando la pista, en 3 pruebas:

1. Tramos activos, con un umbral que sigue a la pista (hay pasajes más fuertes que otros). Por cuadro, el umbral es
   el mayor entre el piso absoluto (FLOOR_DBFS), el piso de ruido local más FLOOR_MARGIN_DB y la envolvente de pico
   local menos PEAK_RANGE_DB. El piso local es el percentil FLOOR_PERCENTILE del nivel en FLOOR_WINDOW_SECONDS; en
   una pista que toca sin parar ese percentil ya es música, así que el término del piso no pasa de la envolvente
   menos FLOOR_CAP_DB, y lo que distingue ruido de música son las pruebas de la nota (3). Con histéresis: el tramo abre con
   el umbral y cierra HYSTERESIS_DB más abajo. Además la pista no puede quedar MIX_RANGE_DB o más por debajo de la
   mezcla (ahí no se oye). Los huecos de hasta GAP_SECONDS se cierran y los tramos más cortos que el mínimo de su
   familia (MIN_SPAN_SECONDS) se descartan. Una nota tiene que superponerse con los tramos MIN_OVERLAP_SECONDS (o la
   mitad de su largo).
2. Sangrado (BLEED_SOURCES, con BLEED_BELOW_DB, y las unidades curadas de Otros contra su pista madre, con
   MOTHER_BLEED_BELOW_DB): si en las bandas armónicas de la nota (la fundamental y sus armónicos) la otra pista tiene
   esos dB o más de energía, la nota es eco de esa pista.
3. Ruido y artefactos, por nota, en sus bandas armónicas: la relación señal a ruido contra los bins vecinos
   (MIN_HARMONIC_SNR_DB), la planitud espectral (los artefactos son de banda ancha: MAX_FLATNESS_DB) y la estabilidad
   de la altura (la parte de los cuadros de la nota donde su altura sobresale, MIN_STABLE_SHARE). La confianza del
   motor no entra: medida, no separa (las notas en silencio de Basic Pitch tienen más confianza que las reales).

Todos los números están acá y salen de la medición de docs/app.md ("Umbral de presencia"), hecha en 2 obras. Sin Qt ni
modelos: corre en el entorno raíz, dentro de la etapa transcribe-track.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np
from scipy.ndimage import maximum_filter1d, percentile_filter

# Análisis: mono a 22,05 kHz, cuadros de 512 muestras (23 ms), espectro de 4096 (5,4 Hz por bin).
SPECTRUM_RATE = 22050
HOP = 512
FFT_SIZE = 4096
FRAME_SECONDS = HOP / SPECTRUM_RATE
SILENCE_DBFS = -120.0
# 1. Tramos activos.
FLOOR_DBFS = -60.0
FLOOR_WINDOW_SECONDS = 10.0
FLOOR_PERCENTILE = 10
FLOOR_MARGIN_DB = 10.0
FLOOR_CAP_DB = 25.0
PEAK_WINDOW_SECONDS = 8.0
PEAK_RANGE_DB = 35.0
HYSTERESIS_DB = 6.0
MIX_RANGE_DB = 30.0
GAP_SECONDS = 0.25
MIN_OVERLAP_SECONDS = 0.05
# Tramo activo mínimo por familia de la ficha: lo pulsado y percutido puede durar menos que lo soplado o cantado.
MIN_SPAN_SECONDS = {"voice": 0.12, "bowed": 0.12, "brass": 0.12, "woodwind": 0.12}
DEFAULT_MIN_SPAN_SECONDS = 0.08
# 2. Sangrado: pista que sangra y la pista de la que trae el eco (el modelo karaoke deja la voz principal en los
# coros); las unidades curadas de Otros se comparan con su pista madre (la contiene, así que nunca la pasan).
BLEED_SOURCES = {"backing_vocals": "lead_vocals"}
BLEED_BELOW_DB = 15.0
MOTHER_BLEED_BELOW_DB = 20.0
# 3. Pruebas de la nota.
HARMONICS = 8
BAND_CENTS = 50.0
NEIGHBOR_SEMITONES = 2.0
MIN_NEIGHBOR_BINS = 3
MIN_HARMONIC_SNR_DB = 3.0
MAX_FLATNESS_DB = -3.0
MIN_STABLE_SHARE = 0.4


@dataclass(frozen=True)
class TrackAudio:
    """Nivel RMS en dBFS por cuadro y potencia del espectro (bins por cuadros) de una pista, desde el segundo 0."""

    levels: np.ndarray
    power: np.ndarray

    def frame(self, seconds: float) -> int:
        return int(seconds / FRAME_SECONDS)

    def frames_of(self, start: float, end: float) -> slice:
        first = min(max(0, self.frame(start)), len(self.levels))
        return slice(first, min(len(self.levels), max(first + 1, self.frame(end) + 1)))

    def level_over(self, start: float, end: float) -> float:
        """El nivel más alto de los cuadros que toca [start, end); fuera de la pista es silencio."""
        chunk = self.levels[self.frames_of(start, end)]
        return float(chunk.max()) if len(chunk) else SILENCE_DBFS


@dataclass(frozen=True)
class NoteSpectrum:
    """Lo que dicen las bandas armónicas de una nota: su relación con los bins vecinos, la planitud del espectro, la
    parte de los cuadros donde su altura sobresale y la energía de esas bandas (para comparar con otra pista)."""

    snr_db: float
    flatness_db: float
    stable_share: float
    band_power: float


@dataclass(frozen=True)
class PresenceResult:
    """Las notas que quedan y cuántas se descartaron: fuera de los tramos activos, por sangrado y por ruido."""

    notes: list[dict]
    dropped_silent: int
    dropped_bleed: int
    dropped_noise: int


def levels_from_samples(mono: np.ndarray) -> np.ndarray:
    """RMS en dBFS por cuadro de HOP muestras; el último cuadro incompleto no cuenta."""
    count = len(mono) // HOP
    power = (mono[:count * HOP].astype(np.float64).reshape(count, HOP) ** 2).mean(axis=1)
    return (10 * np.log10(np.maximum(power, 10 ** (SILENCE_DBFS / 10)))).astype(np.float32)


def analyze_samples(mono: np.ndarray) -> TrackAudio:
    """Nivel y espectro de unas muestras mono a SPECTRUM_RATE, en la misma grilla de cuadros."""
    levels = levels_from_samples(mono)
    spectrum = librosa.stft(mono.astype(np.float32), n_fft=FFT_SIZE, hop_length=HOP, center=True)
    power = (np.abs(spectrum[:, :len(levels)]) ** 2).astype(np.float32)
    return TrackAudio(levels, power)


def read_mono(path: Path) -> np.ndarray:
    samples, _ = librosa.load(str(path), sr=SPECTRUM_RATE, mono=True, res_type="soxr_hq")
    return samples


def read_track_audio(path: Path) -> TrackAudio:
    return analyze_samples(read_mono(path))


def read_levels(path: Path) -> np.ndarray:
    """Solo el nivel (la mezcla), sin espectro."""
    return levels_from_samples(read_mono(path))


def frames_for(seconds: float) -> int:
    return max(1, round(seconds / FRAME_SECONDS))


def frame_thresholds(levels: np.ndarray) -> np.ndarray:
    """El umbral de apertura de cada cuadro (ver el docstring del módulo, prueba 1)."""
    floor = percentile_filter(levels, FLOOR_PERCENTILE, size=frames_for(FLOOR_WINDOW_SECONDS), mode="nearest")
    peak = maximum_filter1d(levels, size=frames_for(PEAK_WINDOW_SECONDS), mode="nearest")
    floor_term = np.minimum(floor + FLOOR_MARGIN_DB, peak - FLOOR_CAP_DB)
    return np.maximum(FLOOR_DBFS, np.maximum(floor_term, peak - PEAK_RANGE_DB))


def find_active_frames(levels: np.ndarray, mix_levels: np.ndarray | None = None,
                       min_span_seconds: float = DEFAULT_MIN_SPAN_SECONDS) -> np.ndarray:
    """Qué cuadros suenan: umbral local con histéresis, la mezcla, huecos cortos cerrados y tramos cortos fuera."""
    opening = frame_thresholds(levels)
    active = np.zeros(len(levels), dtype=bool)
    is_open = False
    for index, level in enumerate(levels):
        is_open = level >= (opening[index] - HYSTERESIS_DB if is_open else opening[index])
        active[index] = is_open
    if mix_levels is not None:
        mix = np.full(len(levels), SILENCE_DBFS, dtype=np.float32)
        shared = min(len(levels), len(mix_levels))
        mix[:shared] = mix_levels[:shared]
        active &= levels > mix - MIX_RANGE_DB
    active = close_gaps(active, frames_for(GAP_SECONDS))
    return drop_short_spans(active, frames_for(min_span_seconds))


def frame_spans(mask: np.ndarray) -> list[tuple[int, int]]:
    """Los tramos de cuadros en True, como (primero, uno después del último)."""
    edges = np.diff(np.concatenate(([0], mask.astype(np.int8), [0])))
    return list(zip(np.flatnonzero(edges == 1).tolist(), np.flatnonzero(edges == -1).tolist()))


def close_gaps(mask: np.ndarray, max_gap_frames: int) -> np.ndarray:
    """Llena los huecos de hasta max_gap_frames cuadros entre dos tramos activos."""
    result = mask.copy()
    spans = frame_spans(mask)
    for (_, previous_end), (next_start, _) in zip(spans, spans[1:]):
        if next_start - previous_end <= max_gap_frames:
            result[previous_end:next_start] = True
    return result


def drop_short_spans(mask: np.ndarray, min_frames: int) -> np.ndarray:
    result = mask.copy()
    for start, end in frame_spans(mask):
        if end - start < min_frames:
            result[start:end] = False
    return result


def active_seconds_over(active: np.ndarray, start: float, end: float) -> float:
    """Segundos de [start, end) que caen en cuadros activos."""
    first = max(0, int(start / FRAME_SECONDS))
    last = min(len(active), int(np.ceil(end / FRAME_SECONDS)))
    total = 0.0
    for index in np.flatnonzero(active[first:last]) + first:
        total += max(0.0, min(end, (index + 1) * FRAME_SECONDS) - max(start, index * FRAME_SECONDS))
    return total


def is_note_present(note: dict, active: np.ndarray) -> bool:
    needed = min(MIN_OVERLAP_SECONDS, (note["end"] - note["start"]) / 2)
    return active_seconds_over(active, note["start"], note["end"]) >= needed


def pitch_frequency(pitch: int) -> float:
    return 440.0 * 2 ** ((pitch - 69) / 12)


def harmonic_bins(pitch: int) -> list[tuple[np.ndarray, np.ndarray]]:
    """Por armónico bajo Nyquist: los bins de su banda (BAND_CENTS alrededor) y los bins vecinos (hasta
    NEIGHBOR_SEMITONES a cada lado, sin la banda), al menos MIN_NEIGHBOR_BINS por lado."""
    bin_hz = SPECTRUM_RATE / FFT_SIZE
    last_bin = FFT_SIZE // 2
    result = []
    for harmonic in range(1, HARMONICS + 1):
        center = pitch_frequency(pitch) * harmonic / bin_hz
        if center >= last_bin - MIN_NEIGHBOR_BINS:
            break
        half_band = max(1.0, center * (2 ** (BAND_CENTS / 1200) - 1))
        half_neighbors = max(half_band + MIN_NEIGHBOR_BINS, center * (2 ** (NEIGHBOR_SEMITONES / 12) - 1))
        band_low, band_high = int(np.floor(center - half_band)), int(np.ceil(center + half_band))
        low, high = max(0, int(np.floor(center - half_neighbors))), min(last_bin, int(np.ceil(center + half_neighbors)))
        band = np.arange(max(0, band_low), min(last_bin, band_high) + 1)
        neighbors = np.concatenate((np.arange(low, max(low, band_low)), np.arange(min(high, band_high) + 1, high + 1)))
        result.append((band, neighbors))
    return result


def band_ratio_db(power: np.ndarray, bins: list[tuple[np.ndarray, np.ndarray]]) -> np.ndarray:
    """Por cuadro (columnas de `power`): la potencia media de las bandas contra la mediana de sus vecinos, en dB."""
    band = sum(power[band_bins].mean(axis=0) for band_bins, _ in bins)
    neighbors = sum(np.median(power[neighbor_bins], axis=0) for _, neighbor_bins in bins)
    return 10 * np.log10(np.maximum(band, 1e-20) / np.maximum(neighbors, 1e-20))


def note_spectrum(note: dict, track: TrackAudio) -> NoteSpectrum | None:
    """Las bandas armónicas de la nota en la pista; None si la nota cae fuera del audio o no tiene armónicos."""
    frames = track.frames_of(note["start"], note["end"])
    bins = harmonic_bins(note["pitch"])
    power = track.power[:, frames]
    if not bins or power.shape[1] == 0:
        return None
    mean_power = power.mean(axis=1, keepdims=True)
    snr = float(band_ratio_db(mean_power, bins)[0])
    stable = float((band_ratio_db(power, bins) >= MIN_HARMONIC_SNR_DB).mean())
    low, high = bins[0][1].min(), bins[-1][1].max()
    region = np.maximum(mean_power[low:high + 1, 0].astype(np.float64), 1e-20)
    flatness = float(10 * np.log10(np.exp(np.log(region).mean()) / region.mean()))
    band_power = float(sum(mean_power[band_bins, 0].sum() for band_bins, _ in bins))
    return NoteSpectrum(snr, flatness, stable, band_power)


def band_power_of(note: dict, track: TrackAudio) -> float:
    frames = track.frames_of(note["start"], note["end"])
    power = track.power[:, frames]
    if power.shape[1] == 0:
        return 0.0
    mean_power = power.mean(axis=1)
    return float(sum(mean_power[band_bins].sum() for band_bins, _ in harmonic_bins(note["pitch"])))


def is_bleed(note: dict, spectrum: NoteSpectrum, source: TrackAudio, below_db: float) -> bool:
    """En las bandas armónicas de la nota, la otra pista suena `below_db` o más por encima."""
    source_power = band_power_of(note, source)
    return source_power > 0 and 10 * np.log10(max(spectrum.band_power, 1e-20) / source_power) <= -below_db


def is_noise(spectrum: NoteSpectrum | None) -> bool:
    """La nota no tiene altura propia: sus armónicos no sobresalen, el espectro es plano o la altura no se sostiene."""
    if spectrum is None:
        return True
    return (spectrum.snr_db < MIN_HARMONIC_SNR_DB or spectrum.flatness_db > MAX_FLATNESS_DB
            or spectrum.stable_share < MIN_STABLE_SHARE)


def gate_notes(notes: list[dict], track: TrackAudio, mix_levels: np.ndarray | None = None,
               source: TrackAudio | None = None, bleed_below_db: float = BLEED_BELOW_DB,
               family: str = "") -> PresenceResult:
    """Las notas que caen donde la pista suena, no son eco de la otra pista (`source`, a `bleed_below_db`) y tienen
    altura propia. `family` es la de la ficha (track_notes.transcription_family), para el tramo mínimo."""
    active = find_active_frames(track.levels, mix_levels, MIN_SPAN_SECONDS.get(family, DEFAULT_MIN_SPAN_SECONDS))
    kept, silent, bleed, noise = [], 0, 0, 0
    for note in notes:
        if not is_note_present(note, active):
            silent += 1
            continue
        spectrum = note_spectrum(note, track)
        if spectrum is not None and source is not None and is_bleed(note, spectrum, source, bleed_below_db):
            bleed += 1
        elif is_noise(spectrum):
            noise += 1
        else:
            kept.append(note)
    return PresenceResult(kept, silent, bleed, noise)
