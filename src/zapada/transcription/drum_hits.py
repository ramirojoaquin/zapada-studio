"""Golpes de batería (TRN-04): un detector de inicios con su intensidad sobre cada pista de DrumSep. Sin modelos.

Cada pista de DrumSep (kick, snare, toms, hi_hat, ride, crash) es una sola pieza, así que alcanza con encontrar dónde
empieza cada golpe y qué tan fuerte es:

1. Candidatos por pista: picos del flujo espectral (librosa), con el pico de amplitud de cada uno y la forma de su
   espectro (energía por bandas, sin el nivel).
2. Filtración entre piezas: la separación deja en cada pista un eco más bajo de las otras piezas. Un candidato que cae
   junto con un golpe mucho más fuerte de otra pista es ese eco si además es débil para su propia pista, o si su
   espectro se parece más a los golpes propios de la otra pista que a los de la suya. El hi-hat que suena junto con
   el bombo tiene espectro de hi-hat y se queda.
3. Compuerta de nivel: lo que queda muy por debajo de los golpes fuertes de su pista, o por debajo del piso absoluto,
   es ruido, y una pista sin golpes fuertes no tiene la pieza.

La intensidad sale del pico de amplitud relativo a los golpes fuertes de la misma pista. Los toms se reparten entre
grave, medio y agudo por la frecuencia dominante de cada golpe. Las notas son General MIDI de percusión (canal 10),
las de `instruments/data/percussion_pieces.toml`.
"""
from __future__ import annotations

import itertools
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import librosa
import numpy as np
import soundfile

from zapada.instruments import percussion

# Pistas de DrumSep y su carril en la tabla de piezas (la pista se llama hi_hat; el carril, hihat).
LANE_BY_STEM = {"kick": "kick", "snare": "snare", "toms": "toms", "hi_hat": "hihat", "ride": "ride", "crash": "crash"}
HOP_LENGTH = 256
# Selección de picos del flujo espectral (segundos): máximo local en ±30 ms, media local en 100 ms antes y después,
# y al menos 40 ms entre dos golpes de la misma pieza (fusas a 140 negras por minuto quedan a 54 ms).
PEAK_MAX_SECONDS = 0.03
PEAK_AVERAGE_SECONDS = 0.10
MIN_GAP_SECONDS = 0.04
# Umbral sobre el flujo normalizado (1 = el percentil 99 del flujo de la pista).
ONSET_DELTA = 0.07
# El pico y el espectro de un golpe se miden entre 10 ms antes y 50 ms después del inicio.
PEAK_BEFORE_SECONDS = 0.01
PEAK_AFTER_SECONDS = 0.05
# Forma del espectro: energía en 24 bandas logarítmicas de 40 Hz a 16 kHz, en dB, sin la media (sin el nivel).
PROFILE_BANDS = 24
PROFILE_LOW_HZ = 40.0
PROFILE_HIGH_HZ = 16000.0
PROFILE_FFT = 4096
# Filtración: otra pista tiene un golpe a ±25 ms y al menos 6 dB más fuerte. Es eco si le gana por 15 dB y queda
# 12 dB debajo de los golpes fuertes de su pista (por nivel), o si le gana por 12 dB, queda 6 dB debajo y su espectro se
# parece más al de la otra pista (por timbre). Elegido sobre la batería de referencia con filtración de -30 a -18 dB.
BLEED_WINDOW_SECONDS = 0.025
BLEED_MARGIN_DB = 6.0
LEVEL_BLEED_MARGIN_DB = 15.0
LEVEL_BLEED_BELOW_DB = 12.0
SPECTRAL_BLEED_MARGIN_DB = 12.0
SPECTRAL_BLEED_BELOW_DB = 6.0
# Golpes propios de una pista (para su espectro típico): los que no coinciden con uno más fuerte de otra pista, a
# menos de 20 dB de los más fuertes de la pista (percentil 99). Con menos de 3 así, los que quedan a menos de 12 dB.
LOUDEST_PERCENTILE = 99
OWN_HIT_RANGE_DB = 20.0
FALLBACK_OWN_RANGE_DB = 12.0
MIN_OWN_HITS = 3
# Compuerta: golpes de referencia en el percentil 90 de los picos; lo que queda 30 dB por debajo, o con el pico por
# debajo de -60 dBFS, es ruido. Una pista cuyos golpes de referencia no llegan a -40 dBFS no tiene la pieza (en una
# obra de banda el crash vacío dejó 215 golpes de eco con referencia en -47,7 dBFS; el ride real, -22,4).
REFERENCE_PERCENTILE = 90
GATE_DB = 30.0
FLOOR_DBFS = -60.0
SILENT_REFERENCE_DBFS = -40.0
# Intensidad: el golpe de referencia vale 100 y cada dB menos resta 99/30 (a 30 dB debajo, 1). Lo de arriba llega a 127.
REFERENCE_VELOCITY = 100
VELOCITY_PER_DB = (REFERENCE_VELOCITY - 1) / GATE_DB
MAX_VELOCITY = 127
# Duración de una nota de percusión: hasta el golpe siguiente de la pista, como mucho 0,1 s.
HIT_SECONDS = 0.1
# Toms: la fundamental se busca entre 50 y 500 Hz en los primeros 80 ms; cada tom necesita al menos 2 golpes. Dos
# alturas a menos de 0,15 octavas (casi 2 semitonos) son el mismo tambor (lo usa la medición de la referencia).
TOM_LOW_HZ = 50.0
TOM_HIGH_HZ = 500.0
TOM_ANALYSIS_SECONDS = 0.08
TOM_GAP_OCTAVES = 0.15
TOM_MIN_GROUP_HITS = 2
MAX_TOMS = 3
# Toms: la fundamental de cada golpe es el pico más grave del espectro a menos de 10 dB del más fuerte (un parcial de
# arriba suele sonar más que la fundamental, y el eco del bombo queda más de 10 dB abajo). Los toms son los picos del
# histograma de las fundamentales (casillas de 1/24 de octava suavizadas con una campana de 1 casilla); un pico con
# menos del 15 % de los golpes es eco de otra pieza o un error de altura. Elegido sobre la referencia
# (scripts/measure-drum-hits.py).
TOM_FUNDAMENTAL_DB = 10.0
TOM_FFT = 8192
TOM_HISTOGRAM_BIN_OCTAVES = 1 / 24
TOM_HISTOGRAM_SMOOTH_BINS = 1.0
TOM_MIN_GROUP_SHARE = 0.15
# Hi-hat abierto o cerrado: la banda desde 5 kHz, en cuadros de 5 ms; se compara el pico de los primeros 20 ms con el
# nivel 150 ms después (o 15 ms antes del golpe siguiente, llevado a 150 ms). En la referencia (scripts/
# measure-drum-hits.py, 4 bancos) el abierto cae de 3,6 a 8,9 dB y el cerrado 14,5 dB o más; el corte va en 10 dB,
# cerca del abierto, porque en una pista real el eco de ride y crash alarga lo que suena después de un cerrado.
HAT_FFT = 1024
HAT_HOP = 220
HAT_BAND_LOW_HZ = 5000.0
HAT_PEAK_SECONDS = 0.02
HAT_SUSTAIN_SECONDS = 0.15
HAT_BEFORE_NEXT_SECONDS = 0.015
HAT_OPEN_MAX_DROP_DB = 10.0
HAT_CLOSED_NOTE = 42
HAT_OPEN_NOTE = 46
SILENCE_DBFS = -120.0


@dataclass(frozen=True)
class DrumHit:
    """Un golpe: inicio en segundos, nota GM y pico en dBFS."""

    start: float
    gm_note: int
    peak_dbfs: float


@dataclass
class Candidates:
    """Candidatos a golpe de una pista: inicios (s), picos (dBFS) y forma del espectro (una fila por candidato)."""

    onsets: np.ndarray
    levels: np.ndarray
    profiles: np.ndarray

    def subset(self, mask: np.ndarray) -> Candidates:
        return Candidates(self.onsets[mask], self.levels[mask], self.profiles[mask])


def read_mono(path: Path) -> tuple[np.ndarray, int]:
    samples, sample_rate = soundfile.read(str(path), dtype="float32", always_2d=True)
    return samples.mean(axis=1), sample_rate


def detect_onsets(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """Inicios de golpe en segundos: picos del flujo espectral, normalizado por su percentil 99."""
    envelope = librosa.onset.onset_strength(y=samples, sr=sample_rate, hop_length=HOP_LENGTH)
    scale = float(np.percentile(envelope, 99)) if envelope.size else 0.0
    if scale <= 0:
        return np.zeros(0)
    frames_per_second = sample_rate / HOP_LENGTH
    peak_frames = max(1, round(PEAK_MAX_SECONDS * frames_per_second))
    average_frames = max(1, round(PEAK_AVERAGE_SECONDS * frames_per_second))
    frames = librosa.util.peak_pick(envelope / scale, pre_max=peak_frames, post_max=peak_frames,
                                    pre_avg=average_frames, post_avg=average_frames, delta=ONSET_DELTA,
                                    wait=max(1, round(MIN_GAP_SECONDS * frames_per_second)))
    return librosa.frames_to_time(frames, sr=sample_rate, hop_length=HOP_LENGTH)


def hit_window(samples: np.ndarray, sample_rate: int, onset: float, next_onset: float | None = None) -> np.ndarray:
    """Las muestras de un golpe; termina antes del golpe siguiente de la pista para no medir su pico."""
    first = max(0, int((onset - PEAK_BEFORE_SECONDS) * sample_rate))
    end = onset + PEAK_AFTER_SECONDS
    if next_onset is not None:
        end = max(onset, min(end, next_onset - PEAK_BEFORE_SECONDS))
    return samples[first:min(len(samples), int(end * sample_rate))]


def band_edges(sample_rate: int) -> np.ndarray:
    """Bordes de las bandas del perfil, en bins de una FFT de PROFILE_FFT puntos."""
    high = min(PROFILE_HIGH_HZ, sample_rate / 2)
    edges_hz = np.geomspace(PROFILE_LOW_HZ, high, PROFILE_BANDS + 1)
    return np.round(edges_hz * PROFILE_FFT / sample_rate).astype(int)


def spectral_profile(window: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """Energía por banda en dB sin la media: dice qué pieza suena, no qué tan fuerte."""
    if window.size == 0:
        return np.zeros(PROFILE_BANDS)
    power = np.abs(np.fft.rfft(window * np.hanning(window.size), n=PROFILE_FFT)) ** 2
    bands = np.array([power[low:max(high, low + 1)].sum() for low, high in itertools.pairwise(edges)])
    decibels = 10 * np.log10(bands + 1e-12)
    return decibels - decibels.mean()


def find_candidates(samples: np.ndarray, sample_rate: int) -> Candidates:
    """Inicios de golpe de una pista con su pico en dBFS y su perfil espectral, sin filtrar nada."""
    onsets = detect_onsets(samples, sample_rate)
    edges = band_edges(sample_rate)
    levels, profiles = [], []
    for index, onset in enumerate(onsets):
        window = hit_window(samples, sample_rate, onset, onsets[index + 1] if index + 1 < len(onsets) else None)
        peak = float(np.max(np.abs(window))) if window.size else 0.0
        levels.append(20 * np.log10(peak) if peak > 0 else SILENCE_DBFS)
        profiles.append(spectral_profile(window, edges))
    return Candidates(np.asarray(onsets, dtype=float), np.array(levels, dtype=float),
                      np.array(profiles, dtype=float).reshape(len(onsets), PROFILE_BANDS))


def louder_neighbors(candidates: dict[str, Candidates], stem: str) -> list[tuple[str | None, float]]:
    """Por candidato de `stem`, la otra pista con el golpe más fuerte a ±BLEED_WINDOW_SECONDS y cuántos dB le gana; si
    ninguna le gana por BLEED_MARGIN_DB o más, (None, 0)."""
    own = candidates[stem]
    neighbors: list[tuple[str | None, float]] = []
    for onset, level in zip(own.onsets, own.levels, strict=True):
        best_stem, best_margin = None, 0.0
        for other, found in candidates.items():
            if other == stem or found.onsets.size == 0:
                continue
            near = np.abs(found.onsets - onset) <= BLEED_WINDOW_SECONDS
            if near.any() and found.levels[near].max() - level > best_margin:
                best_stem, best_margin = other, float(found.levels[near].max() - level)
        neighbors.append((best_stem, best_margin) if best_margin >= BLEED_MARGIN_DB else (None, 0.0))
    return neighbors


def own_template(found: Candidates, neighbors: list[tuple[str | None, float]]) -> np.ndarray | None:
    """Espectro típico de los golpes propios de una pista (mediana de sus perfiles), o None si no tiene golpes."""
    if found.onsets.size == 0:
        return None
    loudest = float(np.percentile(found.levels, LOUDEST_PERCENTILE))
    is_alone = np.array([neighbor is None for neighbor, _ in neighbors])
    own = is_alone & (found.levels >= loudest - OWN_HIT_RANGE_DB)
    if own.sum() < MIN_OWN_HITS:
        own = found.levels >= loudest - FALLBACK_OWN_RANGE_DB
    return np.median(found.profiles[own], axis=0)


def profile_distance(profile: np.ndarray, template: np.ndarray) -> float:
    return float(np.sqrt(np.mean((profile - template) ** 2)))


def suppress_bleed(candidates: dict[str, Candidates]) -> dict[str, Candidates]:
    """Saca de cada pista los candidatos que son eco de otra pieza. Un candidato que cae junto con un golpe más fuerte
    de otra pista es eco si le gana por LEVEL_BLEED_MARGIN_DB y queda LEVEL_BLEED_BELOW_DB debajo de los golpes fuertes
    de su pista, o si le gana por SPECTRAL_BLEED_MARGIN_DB, queda SPECTRAL_BLEED_BELOW_DB debajo y su espectro está más
    cerca del típico de la otra pista que del de la suya."""
    neighbors = {stem: louder_neighbors(candidates, stem) for stem in candidates}
    templates = {stem: own_template(found, neighbors[stem]) for stem, found in candidates.items()}
    kept = {}
    for stem, found in candidates.items():
        is_bleed = np.zeros(found.onsets.size, dtype=bool)
        loudest = float(np.percentile(found.levels, LOUDEST_PERCENTILE)) if found.levels.size else 0.0
        for index, (neighbor, margin) in enumerate(neighbors[stem]):
            if neighbor is None:
                continue
            below = loudest - found.levels[index]
            if margin >= LEVEL_BLEED_MARGIN_DB and below >= LEVEL_BLEED_BELOW_DB:
                is_bleed[index] = True
            elif margin >= SPECTRAL_BLEED_MARGIN_DB and below >= SPECTRAL_BLEED_BELOW_DB:
                profile = found.profiles[index]
                is_bleed[index] = (profile_distance(profile, templates[neighbor])
                                   < profile_distance(profile, templates[stem]))
        kept[stem] = found.subset(~is_bleed)
    return kept


def gate_hits(found: Candidates) -> tuple[Candidates, float]:
    """Deja los golpes a menos de GATE_DB del de referencia y sobre el piso; devuelve los golpes y la referencia."""
    if found.onsets.size == 0:
        return found, 0.0
    reference = float(np.percentile(found.levels, REFERENCE_PERCENTILE))
    if reference < SILENT_REFERENCE_DBFS:
        return found.subset(np.zeros(found.onsets.size, dtype=bool)), reference
    return found.subset((found.levels >= reference - GATE_DB) & (found.levels >= FLOOR_DBFS)), reference


def velocity_for(level_dbfs: float, reference_dbfs: float) -> int:
    """Intensidad MIDI de un golpe según su pico relativo al golpe de referencia de la pista."""
    velocity = REFERENCE_VELOCITY + (level_dbfs - reference_dbfs) * VELOCITY_PER_DB
    return int(min(MAX_VELOCITY, max(1, round(velocity))))


def tom_fundamental(samples: np.ndarray, sample_rate: int, onset: float) -> float:
    """Fundamental de un golpe de tom en Hz: el pico más grave entre TOM_LOW_HZ y TOM_HIGH_HZ a menos de
    TOM_FUNDAMENTAL_DB del más fuerte, en los primeros TOM_ANALYSIS_SECONDS (0 si no hay)."""
    first = max(0, int(onset * sample_rate))
    window = samples[first:first + int(TOM_ANALYSIS_SECONDS * sample_rate)]
    if window.size < 64:
        return 0.0
    size = max(TOM_FFT, window.size)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(window.size), n=size))
    frequencies = np.fft.rfftfreq(size, 1 / sample_rate)
    band = np.flatnonzero((frequencies >= TOM_LOW_HZ) & (frequencies <= TOM_HIGH_HZ))
    magnitudes = spectrum[band]
    if magnitudes.max() <= 0:
        return 0.0
    is_peak = np.r_[False, (magnitudes[1:-1] >= magnitudes[:-2]) & (magnitudes[1:-1] >= magnitudes[2:]), False]
    is_peak[np.argmax(magnitudes)] = True
    strong = np.flatnonzero(is_peak & (magnitudes >= magnitudes.max() * 10 ** (-TOM_FUNDAMENTAL_DB / 20)))
    return float(frequencies[band[strong[0]]])


def high_band_envelope(samples: np.ndarray, sample_rate: int) -> tuple[np.ndarray, float]:
    """Nivel en dB por cuadro de la banda aguda del hi-hat (desde HAT_BAND_LOW_HZ) y cuadros por segundo."""
    spectrum = np.abs(librosa.stft(samples, n_fft=HAT_FFT, hop_length=HAT_HOP, center=True)) ** 2
    frequencies = librosa.fft_frequencies(sr=sample_rate, n_fft=HAT_FFT)
    energy = spectrum[frequencies >= HAT_BAND_LOW_HZ].sum(axis=0)
    return 10 * np.log10(energy + 1e-12), sample_rate / HAT_HOP


def hat_sustain_db(envelope: np.ndarray, frames_per_second: float, onset: float, next_onset: float | None) -> float:
    """Cuántos dB cae la banda aguda de un golpe de hi-hat desde su pico (primeros HAT_PEAK_SECONDS) hasta
    HAT_SUSTAIN_SECONDS después, o hasta poco antes del golpe siguiente si llega antes. El cerrado se apaga enseguida
    (cae mucho); el abierto sigue sonando (cae poco)."""
    first = round(onset * frames_per_second)
    peak_end = first + max(1, round(HAT_PEAK_SECONDS * frames_per_second))
    if first >= len(envelope):
        return 0.0
    peak = float(envelope[first:peak_end].max())
    measured = onset + HAT_SUSTAIN_SECONDS
    if next_onset is not None:
        measured = min(measured, next_onset - HAT_BEFORE_NEXT_SECONDS)
    elapsed = max(measured - onset, HAT_PEAK_SECONDS)
    frame = min(len(envelope) - 1, round((onset + elapsed) * frames_per_second))
    drop = peak - float(envelope[max(peak_end, frame - 1):frame + 2].mean()) if frame >= peak_end else 0.0
    # Un golpe medido antes de tiempo (el siguiente llega pronto) cae menos: se lleva la caída a HAT_SUSTAIN_SECONDS.
    return drop * HAT_SUSTAIN_SECONDS / elapsed


def is_open_hat(sustain_drop_db: float) -> bool:
    return sustain_drop_db < HAT_OPEN_MAX_DROP_DB


def group_toms(frequencies: list[float]) -> list[int]:
    """Índice de tom de cada golpe (0 el más grave). Los toms son los picos del histograma de las fundamentales (en
    octavas, suavizado): hasta MAX_TOMS picos, cada uno con al menos TOM_MIN_GROUP_SHARE de los golpes a su alrededor
    (y TOM_MIN_GROUP_HITS); cada golpe va al pico más cercano. Un pico chico es eco de otra pieza o un error de
    altura, y sus golpes van al tom más cercano."""
    if not frequencies:
        return []
    octaves = np.log2(np.maximum(np.array(frequencies), 1.0))
    low = octaves.min() - 4 * TOM_HISTOGRAM_BIN_OCTAVES
    counts = np.bincount(((octaves - low) / TOM_HISTOGRAM_BIN_OCTAVES).astype(int),
                         minlength=int((octaves.max() - low) / TOM_HISTOGRAM_BIN_OCTAVES) + 5).astype(float)
    offsets = np.arange(-3, 4)
    kernel = np.exp(-0.5 * (offsets / TOM_HISTOGRAM_SMOOTH_BINS) ** 2)
    density = np.convolve(counts, kernel / kernel.sum(), mode="same")
    is_peak = (density >= np.r_[0.0, density[:-1]]) & (density > np.r_[density[1:], 0.0])
    centers = low + (np.flatnonzero(is_peak) + 0.5) * TOM_HISTOGRAM_BIN_OCTAVES
    minimum = max(TOM_MIN_GROUP_HITS, TOM_MIN_GROUP_SHARE * len(octaves))
    kept = list(centers)
    while len(kept) > 1:
        nearest = np.argmin(np.abs(octaves[:, None] - np.array(kept)[None, :]), axis=1)
        sizes = np.bincount(nearest, minlength=len(kept))
        if sizes.min() >= minimum and len(kept) <= MAX_TOMS:
            break
        kept.pop(int(np.argmin(sizes)))
    nearest = np.argmin(np.abs(octaves[:, None] - np.array(sorted(kept))[None, :]), axis=1)
    return nearest.tolist()


def tom_notes(group_count: int) -> list[int]:
    """Notas GM de los toms de grave a agudo según cuántos se encontraron (las piezas del carril toms de la tabla)."""
    notes = sorted(piece.gm_note for piece in percussion.load_pieces() if piece.lane == "toms")
    if group_count >= len(notes):
        return notes
    if group_count == 1:
        return [notes[len(notes) // 2]]
    return [notes[0], notes[-1]]


def name_hits(samples: np.ndarray, sample_rate: int, stem: str, found: Candidates) -> list[DrumHit]:
    """Nota GM de cada golpe de una pista; los toms, por su fundamental, y el hi-hat, abierto o cerrado."""
    lane = LANE_BY_STEM[stem]
    if lane == "toms":
        groups = group_toms([tom_fundamental(samples, sample_rate, onset) for onset in found.onsets])
        notes = tom_notes(max(groups, default=0) + 1)
        gm_notes = [notes[group] for group in groups]
    elif lane == "hihat":
        envelope, frames_per_second = high_band_envelope(samples, sample_rate)
        following = [*found.onsets[1:], None]
        gm_notes = [HAT_OPEN_NOTE if is_open_hat(hat_sustain_db(envelope, frames_per_second, onset, next_onset))
                    else HAT_CLOSED_NOTE for onset, next_onset in zip(found.onsets, following, strict=False)]
    else:
        gm_notes = [percussion.default_piece_for_lane(lane).gm_note] * found.onsets.size
    return [DrumHit(round(float(onset), 4), note, float(level))
            for onset, note, level in zip(found.onsets, gm_notes, found.levels, strict=True)]


def detect_kit_hits(stems: dict[str, tuple[np.ndarray, int]],
                    on_stem_read: Callable[[int, int], None] | None = None) -> dict[str, tuple[list[DrumHit], float]]:
    """Golpes de cada pista de DrumSep (nombre a muestras mono y frecuencia), sin el eco de las otras piezas. Devuelve
    por pista sus golpes y su nivel de referencia en dBFS (para la intensidad). `on_stem_read(hechas, total)` avisa
    cada pista analizada (lo que más tarda)."""
    unknown = sorted(set(stems) - set(LANE_BY_STEM))
    if unknown:
        raise ValueError(f"pistas de batería desconocidas: {unknown}")
    candidates = {}
    for stem, (samples, sample_rate) in stems.items():
        candidates[stem] = find_candidates(samples, sample_rate)
        if on_stem_read is not None:
            on_stem_read(len(candidates), len(stems))
    results = {}
    for stem, found in suppress_bleed(candidates).items():
        samples, sample_rate = stems[stem]
        gated, reference = gate_hits(found)
        results[stem] = (name_hits(samples, sample_rate, stem, gated), reference)
    return results


def hits_to_notes(hits: list[DrumHit], reference_dbfs: float) -> list[dict]:
    """Notas de notes.json para los golpes de una pista: cada una dura hasta el golpe siguiente, como mucho
    HIT_SECONDS."""
    ordered = sorted(hits, key=lambda hit: hit.start)
    notes = []
    for index, hit in enumerate(ordered):
        following = ordered[index + 1].start if index + 1 < len(ordered) else hit.start + HIT_SECONDS
        notes.append({"pitch": hit.gm_note, "start": hit.start,
                      "end": round(min(hit.start + HIT_SECONDS, following), 4),
                      "velocity": velocity_for(hit.peak_dbfs, reference_dbfs), "hand": None})
    return notes
