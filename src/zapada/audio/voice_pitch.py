"""Evaluación con el micrófono (COMP-05), sin Qt: la altura que se canta o se toca, en el tiempo de la obra y con la
latencia compensada, el desvío en cents contra la nota de la parte y la coincidencia que hace avanzar el modo espera.

El analizador recibe los bloques del micrófono (`AudioInput`) y cada `HOP_SECONDS` mide la altura de la última ventana
con el afinador (`tuning.PitchDetector`, sin duplicarlo). La nota se compara sin importar la octava: una voz de hombre
canta una melodía de mujer una octava abajo y sigue siendo la misma melodía.
"""
from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from zapada.audio import tuning

# Cada cuánto se mide la altura (s); con bloques de 1024 muestras salen ~15 lecturas por segundo, que siguen un vibrato
# (5 a 7 Hz) y cuestan ~7 % de un núcleo.
HOP_SECONDS = 0.05
# A menos de esto de la nota (cents) la altura cantada vale por acertada.
TOLERANCE_CENTS = 50.0
# Lecturas seguidas (con la mediana dentro de la tolerancia) para dar una nota por cantada: 0,15 s.
HOLD_READINGS = 3
# Dispersión máxima (cents) de esas lecturas para darlas por una sola nota sostenida y no por un deslizamiento.
HOLD_SPREAD_CENTS = 120.0
# Una nota ya dada no vuelve a valer hasta que el sonido cambie en más de esto (cents) o haya un silencio.
RELEASE_CENTS = 100.0
# Lecturas sin altura seguidas que cuentan como silencio: una suelta (el detector duda con un seno puro o un grave) no
# corta una nota sostenida ni suma un error de más.
SILENCE_READINGS = 2
CENTS_PER_OCTAVE = 1200.0
# Piano acústico (experimental): un parcial cuenta si su pico supera tantas veces la mediana de su banda, y cuántas
# lecturas seguidas hacen falta para darlo por tocado.
PRESENCE_RATIO = 6.0
PRESENCE_READINGS = 2
PRESENCE_SEARCH_CENTS = 35.0
PRESENCE_BAND_RATIO = 1.5
# Una nota de la parte cuenta como acertada si al menos esta parte de las lecturas de su duración está afinada.
HIT_SHARE = 0.5


@dataclass(frozen=True, slots=True)
class SungPitch:
    """Una lectura del micrófono: el instante (en la línea de tiempo que usó el analizador, ya sin la latencia), la
    altura MIDI con decimales (NaN si no hay un sonido con altura) y las notas presentes si se pidió la detección por
    bloques del piano."""

    time: float
    midi: float
    level_db: float = -math.inf
    present: frozenset[int] = field(default_factory=frozenset)

    @property
    def is_voiced(self) -> bool:
        return not math.isnan(self.midi)


def deviation_cents(sung_midi: float, target_midi: float, is_octave_free: bool = True) -> float:
    """Cuántos cents está la altura cantada por encima (positivo) de la nota. Sin octava: la distancia al
    equivalente de la nota más cercano, de -600 a +600."""
    cents = (sung_midi - target_midi) * tuning.CENTS_PER_SEMITONE
    if not is_octave_free:
        return cents
    return (cents + CENTS_PER_OCTAVE / 2) % CENTS_PER_OCTAVE - CENTS_PER_OCTAVE / 2


def fold_to_octave_of(sung_midi: float, target_midi: float) -> float:
    """La altura cantada en la octava de la nota (para dibujarla sobre su barra)."""
    return sung_midi + tuning.SEMITONES_PER_OCTAVE * round((target_midi - sung_midi) / tuning.SEMITONES_PER_OCTAVE)


class PitchAnalyzer:
    """Convierte los bloques del micrófono en lecturas de altura. `push` recibe el bloque y el instante de su final en
    la línea de tiempo del llamador; la lectura se ubica en el centro de la ventana menos la latencia calibrada, que es
    cuando se cantó. Un analizador por flujo: no es seguro entre hilos."""

    def __init__(self, detector: tuning.PitchDetector | None = None, latency_seconds: float = 0.0,
                 reference_hz: float = tuning.STANDARD_REFERENCE_HZ) -> None:
        self.detector = detector or tuning.PitchDetector()
        self.latency_seconds = latency_seconds
        self.reference_hz = reference_hz
        self._window = np.zeros(0, dtype=np.float32)
        self._sample_rate = 0
        self._frames_since_reading = 0

    def push(self, block: np.ndarray, sample_rate: int, end_time: float,
             candidates: Sequence[int] = ()) -> SungPitch | None:
        """Suma un bloque; devuelve una lectura cuando pasó un paso y hay una ventana entera, si no None. Con
        `candidates` (notas MIDI) detecta cuáles suenan por bloques en lugar de medir una sola altura."""
        if sample_rate != self._sample_rate:
            self._sample_rate = sample_rate
            self._window = np.zeros(0, dtype=np.float32)
            self._frames_since_reading = 0
        size = int(tuning.ANALYSIS_SECONDS * sample_rate)
        self._window = np.concatenate([self._window, block])[-size:]
        self._frames_since_reading += len(block)
        if len(self._window) < size or self._frames_since_reading < HOP_SECONDS * sample_rate:
            return None
        self._frames_since_reading = 0
        time = end_time - tuning.ANALYSIS_SECONDS / 2 - self.latency_seconds
        if candidates:
            return SungPitch(time, math.nan, tuning.level_db(self._window),
                             detect_present_notes(self._window, sample_rate, candidates, self.reference_hz))
        reading = self.detector.detect(self._window, sample_rate, self.reference_hz)
        if reading is None:
            return SungPitch(time, math.nan, tuning.level_db(self._window))
        return SungPitch(time, tuning.frequency_to_midi(reading.frequency_hz, self.reference_hz), reading.level_db)


def detect_present_notes(window: np.ndarray, sample_rate: int, candidates: Iterable[int],
                         reference_hz: float = tuning.STANDARD_REFERENCE_HZ) -> frozenset[int]:
    """De las notas MIDI dadas, las que suenan en la ventana (piano acústico, experimental): el pico del espectro en la
    frecuencia de la nota tiene que superar `PRESENCE_RATIO` veces la mediana de su banda. Un armónico de otra nota
    puede confundirse con una candidata, por eso solo se mira entre las notas que se esperan."""
    if tuning.level_db(window) < tuning.MIN_LEVEL_DB:
        return frozenset()
    length = len(window)
    spectrum = np.abs(np.fft.rfft(window * np.hanning(length), n=tuning.padded_length(length)))
    bin_hz = sample_rate / ((len(spectrum) - 1) * 2)
    margin = 2.0 ** (PRESENCE_SEARCH_CENTS / CENTS_PER_OCTAVE)
    present = set()
    for note in candidates:
        frequency = tuning.midi_to_frequency(note, reference_hz)
        if frequency * PRESENCE_BAND_RATIO >= sample_rate / 2:
            continue
        peak = spectrum[int(frequency / margin / bin_hz):int(frequency * margin / bin_hz) + 1]
        band = spectrum[int(frequency / PRESENCE_BAND_RATIO / bin_hz):int(frequency * PRESENCE_BAND_RATIO / bin_hz) + 1]
        if len(peak) and len(band) and float(peak.max()) >= PRESENCE_RATIO * max(float(np.median(band)), 1e-12):
            present.add(note)
    return frozenset(present)


class MatchKind(Enum):
    NONE = "none"
    HIT = "hit"
    WRONG = "wrong"


@dataclass(frozen=True, slots=True)
class Match:
    """Qué hizo la última lectura: nada, acertó una nota esperada (`note`) o sostuvo otra que no se esperaba."""

    kind: MatchKind
    note: int | None = None
    cents: float = 0.0


NO_MATCH = Match(MatchKind.NONE)


class SungNoteMatcher:
    """Hace avanzar el modo espera con una melodía de una voz: una nota esperada se acierta cuando las últimas
    `HOLD_READINGS` lecturas, con su mediana a menos de `tolerance_cents` de ella, se sostienen. Una nota que ya dio
    resultado no vuelve a contar hasta que el sonido se corra o haya un silencio (una nota larga no suma aciertos ni
    errores de más); un silencio (`SILENCE_READINGS` lecturas sin altura seguidas) reinicia todo."""

    def __init__(self, tolerance_cents: float = TOLERANCE_CENTS, is_octave_free: bool = True) -> None:
        self.tolerance_cents = tolerance_cents
        self.is_octave_free = is_octave_free
        self._recent: deque[float] = deque(maxlen=HOLD_READINGS)
        self._latched: float | None = None
        self._unvoiced_run = 0

    def reset(self) -> None:
        self._recent.clear()
        self._latched = None
        self._unvoiced_run = 0

    def update(self, sung: SungPitch, expected: Iterable[int]) -> Match:
        if not sung.is_voiced:
            self._unvoiced_run += 1
            if self._unvoiced_run >= SILENCE_READINGS:
                self.reset()
            return NO_MATCH
        self._unvoiced_run = 0
        self._recent.append(sung.midi)
        if len(self._recent) < HOLD_READINGS:
            return NO_MATCH
        if (max(self._recent) - min(self._recent)) * tuning.CENTS_PER_SEMITONE > HOLD_SPREAD_CENTS:
            return NO_MATCH
        held = float(np.median(self._recent))
        if self._latched is not None:
            if abs(deviation_cents(held, self._latched, self.is_octave_free)) <= RELEASE_CENTS:
                return NO_MATCH
            self._latched = None
        candidates = tuple(expected)
        if not candidates:
            return NO_MATCH
        best = min(candidates, key=lambda note: abs(deviation_cents(held, note, self.is_octave_free)))
        cents = deviation_cents(held, best, self.is_octave_free)
        self._latched = held
        if abs(cents) <= self.tolerance_cents:
            return Match(MatchKind.HIT, best, cents)
        return Match(MatchKind.WRONG, round(held), cents)


class PresenceMatcher:
    """Lo mismo para el piano acústico: una nota esperada se da por tocada cuando aparece en `PRESENCE_READINGS`
    lecturas seguidas; deja de contar cuando desaparece (la tecla se suelta o el sonido muere)."""

    def __init__(self) -> None:
        self._streaks: dict[int, int] = {}
        self._done: set[int] = set()

    def reset(self) -> None:
        self._streaks.clear()
        self._done.clear()

    def update(self, sung: SungPitch, expected: Iterable[int]) -> list[int]:
        """Las notas esperadas que acaban de confirmarse."""
        present = sung.present & set(expected)
        self._done &= present
        self._streaks = {note: self._streaks.get(note, 0) + 1 for note in present}
        confirmed = [note for note, count in self._streaks.items()
                     if count >= PRESENCE_READINGS and note not in self._done]
        self._done.update(confirmed)
        return sorted(confirmed)


@dataclass(frozen=True, slots=True)
class NoteEvaluation:
    """Cómo salió una nota de la parte: cuántas lecturas cayeron en su duración, qué parte estaba afinada, el desvío
    medio con signo (cents) de las que tenían altura y si cuenta por acertada."""

    reading_count: int
    in_tune_share: float
    mean_cents: float
    is_hit: bool


def evaluate_notes(times: np.ndarray, midis: np.ndarray, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray,
                   tolerance_cents: float = TOLERANCE_CENTS, is_octave_free: bool = True) -> list[NoteEvaluation]:
    """Evalúa una toma completa contra las notas de la parte: `times` y `midis` son las lecturas (NaN sin altura) ya
    compensadas por la latencia. Una nota se acierta si al menos la mitad de sus lecturas está dentro de la
    tolerancia."""
    results = []
    for start, end, pitch in zip(starts, ends, pitches, strict=True):
        values = midis[(times >= start) & (times < end)]
        voiced = values[~np.isnan(values)]
        if not len(voiced):
            results.append(NoteEvaluation(len(values), 0.0, 0.0, False))
            continue
        cents = np.array([deviation_cents(float(value), float(pitch), is_octave_free) for value in voiced])
        share = float(np.count_nonzero(np.abs(cents) <= tolerance_cents)) / len(values)
        results.append(NoteEvaluation(len(values), share, float(cents.mean()), share >= HIT_SHARE))
    return results
