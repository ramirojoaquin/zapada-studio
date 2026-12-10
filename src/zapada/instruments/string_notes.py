"""Las notas de una parte puestas en un instrumento de cuerdas, para los visores de F9a (VIS-10, VIS-13, VIS-19,
VIS-21, VIS-24). Sin interfaz: numpy y los algoritmos de digitación de F3.

- Cuerdas con trastes: cuerda y traste de la tablatura (`tablature.build_tab_notes`, Viterbi de VIS-11) con la
  afinación, la cejilla y la zona del mástil elegidas, y el dedo de cada nota según la posición de la mano
  (`instruments.fretted.hand_positions`, un dedo por traste).
- Cuerdas frotadas: posición y dedo de `instruments.bowed.assign_bowed` sobre la línea de arriba (la nota más aguda
  de cada ataque; un ataque que entra debajo de una nota más aguda que sigue sonando no se toca, y una nota nueva
  corta la que sonaba). Una sección (TRN-06) trae acordes: de las otras notas del ataque se toca, como doble cuerda,
  la más aguda que cae en la cuerda vecina más grave con la mano en la misma posición; empieza con la de arriba y no
  dura más que ella. Lo demás no se toca y cuenta como descartado.

Las dos corren de octava lo que no entra en el instrumento (VIS-06) y guardan cuántas octavas para avisarlo. Las
consultas por tiempo (lo que suena, el ataque actual, los que siguen) son búsquedas binarias sobre los arreglos, así
que cuestan lo mismo en cualquier punto de la obra. El rasgueo del ukelele (VIS-21) sale de los ataques de acordes.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache

import numpy as np

from zapada.instruments.bowed import BowedPosition, assign_bowed, bowed_options, highest_bowed_note
from zapada.instruments.fretted import StringPosition, event_fingers, hand_positions
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range
from zapada.instruments.tablature import (
    ONSET_TOLERANCE_SECONDS,
    Neck,
    build_tab_notes,
    group_events,
    most_common_shift,
    split_segments,
)
from zapada.score.harmony import ChordReading, read_chord

# Grados por distancia en semitones desde la fundamental, para el modo Intervalos y la función del bajo.
INTERVAL_LABELS = ("R", "b2", "2", "b3", "3", "4", "b5", "5", "#5", "6", "b7", "7")
MIN_CHORD_PITCH_CLASSES = 3
CHORD_LOOKAHEAD_EVENTS = 24  # ataques que se miran hacia atrás (acorde actual) y hacia adelante (el siguiente)
# Rasgueo: la unidad de la grilla es la mediana entre ataques de acordes, llevada a una corchea de tempo común.
MIN_STRUM_UNIT_SECONDS = 0.15
MAX_STRUM_UNIT_SECONDS = 0.6
STRUM_SLOTS_PER_BAR = 8
DOWN, UP, REST = "down", "up", "rest"


@dataclass(frozen=True)
class StringNotes:
    """Notas puestas en las cuerdas, ordenadas por inicio. `strings` es el índice de la cuerda en la afinación (0 la
    más grave en las fichas de guitarra y bajo); `frets` es el traste absoluto (con trastes) o los semitonos desde
    la cuerda al aire (frotadas); `fingers` es el dedo (0 al aire); `hand_positions` es el traste del dedo 1 (con
    trastes) o la posición de la mano (frotadas, 0 al aire). `event_starts` y `event_first` marcan los ataques: las
    notas del ataque `e` van de `event_first[e]` a `event_first[e + 1]`."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    strings: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    frets: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    fingers: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    hand_positions: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    octaves: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    event_starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    event_first: np.ndarray = field(default_factory=lambda: np.zeros(1, dtype=np.int64))
    dropped: int = 0
    longest: float = 0.0
    velocities: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))

    def __len__(self) -> int:
        return len(self.starts)

    @property
    def event_count(self) -> int:
        return len(self.event_starts)

    def octave_shift(self) -> int:
        return most_common_shift(self.octaves)

    def event_notes(self, event: int) -> range:
        return range(int(self.event_first[event]), int(self.event_first[event + 1]))

    def sounding(self, seconds: float) -> np.ndarray:
        """Las notas que suenan en el instante (empezaron y no terminaron)."""
        last = int(np.searchsorted(self.starts, seconds, side="right"))
        first = int(np.searchsorted(self.starts, seconds - self.longest, side="left"))
        candidates = np.arange(first, last)
        return candidates[self.ends[first:last] > seconds]

    def current_event(self, seconds: float) -> int:
        """El último ataque que empezó (-1 antes del primero)."""
        return int(np.searchsorted(self.event_starts, seconds, side="right")) - 1

    def upcoming_events(self, seconds: float, count: int) -> range:
        """Los `count` ataques que empiezan después del instante."""
        first = int(np.searchsorted(self.event_starts, seconds, side="right"))
        return range(first, min(self.event_count, first + count))

    def event_pitches(self, event: int) -> tuple[int, ...]:
        return tuple(int(pitch) for pitch in self.pitches[self.event_notes(event)])


def _events_of(starts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Inicio y primera nota de cada ataque (notas que empiezan a menos de ONSET_TOLERANCE_SECONDS del primero)."""
    event_starts: list[float] = []
    event_first: list[int] = []
    event_start = -np.inf
    for position, start in enumerate(starts):
        if start - event_start > ONSET_TOLERANCE_SECONDS:
            event_start = float(start)
            event_starts.append(event_start)
            event_first.append(position)
    event_first.append(len(starts))
    return np.asarray(event_starts, dtype=np.float64), np.asarray(event_first, dtype=np.int64)


def _finish(starts, ends, pitches, strings, frets, fingers, hand, octaves, dropped: int,
            velocities=None) -> StringNotes:
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    event_starts, event_first = _events_of(starts)
    return StringNotes(starts, ends, np.asarray(pitches, dtype=np.int16), np.asarray(strings, dtype=np.int16),
                       np.asarray(frets, dtype=np.int16), np.asarray(fingers, dtype=np.int16),
                       np.asarray(hand, dtype=np.int16), np.asarray(octaves, dtype=np.int16), event_starts,
                       event_first, dropped, float((ends - starts).max()) if len(starts) else 0.0,
                       np.zeros(len(starts), dtype=np.int16) if velocities is None
                       else np.asarray(velocities, dtype=np.int16))


def build_fretted_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument,
                        transpose: int, neck: Neck, velocities: np.ndarray | None = None) -> StringNotes:
    """Las notas en un mástil con trastes: cuerda, traste, dedo y posición de la mano."""
    tab = build_tab_notes(starts, ends, pitches, instrument, transpose, neck, velocities)
    if not len(tab):
        return StringNotes(dropped=tab.dropped)
    tuning = np.asarray(neck.tuning, dtype=np.int16)
    shown = tuning[tab.strings] + tab.frets
    event_starts, event_first = _events_of(tab.starts)
    places = [StringPosition(int(string), int(fret), int(fret) == neck.capo)
              for string, fret in zip(tab.strings, tab.frets, strict=True)]
    events = [places[event_first[event]:event_first[event + 1]] for event in range(len(event_starts))]
    positions = hand_positions(events)
    hand = np.repeat(np.asarray(positions, dtype=np.int16), np.diff(event_first))
    fingers = [finger for event, position in zip(events, positions, strict=True)
               for finger in event_fingers(event, position)]
    return _finish(tab.starts, tab.ends, shown, tab.strings, tab.frets, fingers, hand, tab.octaves, tab.dropped,
                   tab.velocities)


def build_bowed_notes(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, instrument: Instrument,
                      transpose: int, fixed_position: int = 0, velocities: np.ndarray | None = None) -> StringNotes:
    """La línea de arriba en un instrumento de cuerdas frotadas, con sus dobles cuerdas: cuerda, posición y dedo de
    cada nota. En cada ataque va primero la nota de la línea y después su doble cuerda, con el mismo inicio."""
    open_strings = instrument.strings
    if not open_strings or not len(starts):
        return StringNotes(dropped=len(starts))
    low = max(instrument.range_low, min(open_strings))
    high = max(low, min(instrument.range_high, highest_bowed_note(open_strings)))
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    shown = np.asarray(pitches, dtype=np.int32) + transpose
    fits = [fit_to_range(int(pitch), low, high) for pitch in shown]
    fitted = np.array([fit.midi for fit in fits], dtype=np.int32)
    octaves = np.array([fit.octaves for fit in fits], dtype=np.int16)
    kept = np.flatnonzero([fit.adjustment != RangeAdjustment.NO_FIT for fit in fits])
    # group_events ordena cada ataque de grave a agudo.
    attacks = [kept[event] for event in group_events(starts[kept], fitted[kept])]
    # Las notas de un ataque empiezan juntas, en la primera: así cada ataque queda a más de ONSET_TOLERANCE_SECONDS
    # del siguiente y _finish los vuelve a agrupar igual.
    onsets = starts.copy()
    for attack in attacks:
        onsets[attack] = starts[attack].min()
    line, line_ends = top_line(attacks, onsets, ends, fitted)
    columns: dict[str, list] = {"position": [], "start": [], "end": [], "string": [], "fret": [], "finger": [],
                                "hand": []}

    def add(position: int, start: float, end: float, option: BowedPosition) -> None:
        columns["position"].append(position)
        columns["start"].append(start)
        columns["end"].append(end)
        columns["string"].append(option.string)
        columns["fret"].append(int(fitted[position]) - open_strings[option.string])
        columns["finger"].append(option.finger)
        columns["hand"].append(option.position)

    attack_of = {int(event[-1]): event for event in line}
    for segment in split_segments([event[-1:] for event in line], onsets, line_ends):
        tops = [int(event[0]) for event in segment]
        chosen = assign_bowed([int(fitted[position]) for position in tops], open_strings, fixed_position)
        for top, options in zip(tops, chosen, strict=False):
            add(top, float(onsets[top]), float(line_ends[top]), options[0])
            below = attack_of[top][:-1][::-1]
            double_stop = find_double_stop(below[fitted[below] < fitted[top]], fitted, open_strings, options[0])
            if double_stop is None:
                continue
            partner, option = double_stop
            partner_end = min(float(ends[partner]), float(line_ends[top]))
            if partner_end > onsets[top]:
                add(partner, float(onsets[top]), partner_end, option)
    order = np.asarray(columns["position"], dtype=np.int64)
    return _finish(columns["start"], columns["end"], fitted[order], columns["string"], columns["fret"],
                   columns["finger"], columns["hand"], octaves[order], len(shown) - len(order),
                   None if velocities is None else np.asarray(velocities, dtype=np.int16)[order])


def top_line(attacks: list[np.ndarray], starts: np.ndarray, ends: np.ndarray,
             pitches: np.ndarray) -> tuple[list[np.ndarray], np.ndarray]:
    """Los ataques de la línea de arriba y el final de cada nota de la línea (`ends` con los cortes).

    Un ataque cuya nota más aguda entra mientras suena una nota más aguda de la línea no se toca (es otra voz, más
    abajo); si no, el ataque sigue la línea y corta la nota que sonaba."""
    line: list[np.ndarray] = []
    line_ends = np.array(ends, dtype=np.float64)
    for event in attacks:
        top = int(event[-1])
        onset = float(starts[top])
        if line:
            previous = int(line[-1][-1])
            if line_ends[previous] > onset:
                if pitches[previous] > pitches[top]:
                    continue
                line_ends[previous] = onset
        line.append(event)
    return line, line_ends


def find_double_stop(below: np.ndarray, pitches: np.ndarray, open_strings: tuple[int, ...],
                     top: BowedPosition) -> tuple[int, BowedPosition] | None:
    """La nota de `below` (de aguda a grave) que se toca junto con la de arriba: la primera que cae en la cuerda
    vecina más grave, al aire o con la mano en la misma posición (la 1.ª si la de arriba va al aire)."""
    if top.string == 0:
        return None
    hand = top.position or 1
    for position in below:
        for option in bowed_options(int(pitches[position]), open_strings):
            if option.string == top.string - 1 and (option.open or option.position == hand):
                return int(position), option
    return None


@dataclass(frozen=True)
class HarmonyNotes:
    """Las notas de la obra que dan la armonía (la fuente principal: el piano o la mezcla), ordenadas por inicio y
    ya transpuestas, para leer el acorde que acompaña al bajo (VIS-13)."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    pitches: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int16))
    longest: float = 0.0

    def __len__(self) -> int:
        return len(self.starts)

    def sounding_pitches(self, seconds: float) -> tuple[int, ...]:
        last = int(np.searchsorted(self.starts, seconds, side="right"))
        first = int(np.searchsorted(self.starts, seconds - self.longest, side="left"))
        return tuple(int(pitch) for pitch in self.pitches[first:last][self.ends[first:last] > seconds])


def build_harmony(starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, transpose: int) -> HarmonyNotes:
    order = np.argsort(starts, kind="stable")
    starts = np.asarray(starts, dtype=np.float64)[order]
    ends = np.asarray(ends, dtype=np.float64)[order]
    return HarmonyNotes(starts, ends, (np.asarray(pitches, dtype=np.int16) + transpose)[order],
                        float((ends - starts).max()) if len(starts) else 0.0)


@lru_cache(maxsize=512)
def read_chord_of(pitches: tuple[int, ...]) -> ChordReading | None:
    """El acorde de un conjunto de alturas (None si tiene menos de 3 clases de altura)."""
    if len({pitch % 12 for pitch in pitches}) < MIN_CHORD_PITCH_CLASSES:
        return None
    return read_chord(pitches)


def chord_at(notes: StringNotes, seconds: float) -> ChordReading | None:
    """El acorde que suena: lo que suena en el instante o, en un arpegio o una melodía, el último ataque con acorde
    (de los CHORD_LOOKAHEAD_EVENTS anteriores)."""
    sounding = read_chord_of(tuple(sorted(int(pitch) for pitch in notes.pitches[notes.sounding(seconds)])))
    if sounding is not None:
        return sounding
    current = notes.current_event(seconds)
    for event in range(current, max(-1, current - CHORD_LOOKAHEAD_EVENTS), -1):
        reading = read_chord_of(notes.event_pitches(event))
        if reading is not None:
            return reading
    return None


def chord_at_event(notes: StringNotes, event: int) -> ChordReading | None:
    """El acorde que suena apenas empieza un ataque: sus notas y las que siguen sonando (en un arpeggio, el acorde
    se arma con las notas anteriores que quedan sonando)."""
    moment = float(notes.event_starts[event]) + ONSET_TOLERANCE_SECONDS
    return read_chord_of(tuple(sorted(int(pitch) for pitch in notes.pitches[notes.sounding(moment)])))


def next_chord(notes: StringNotes, seconds: float, current: ChordReading | None) -> tuple[int, ChordReading] | None:
    """El próximo ataque con un acorde distinto del actual (en los próximos CHORD_LOOKAHEAD_EVENTS), o None."""
    for event in notes.upcoming_events(seconds, CHORD_LOOKAHEAD_EVENTS):
        reading = chord_at_event(notes, event)
        if reading is not None and (current is None or reading.symbol != current.symbol):
            return event, reading
    return None


def interval_label(midi: int, chord: ChordReading | None) -> str:
    """El grado de la nota en el acorde ("R", "3", "b7"...), o vacío sin acorde."""
    if chord is None or chord.root is None:
        return ""
    for spelled, role in zip(chord.spelled, chord.roles, strict=True):
        if spelled.midi % 12 == midi % 12 and role:
            return role
    return INTERVAL_LABELS[(midi - chord.root.midi) % 12]


@dataclass(frozen=True)
class StrumStrokes:
    """Golpes del rasgueo: uno por ataque de acorde, con su sentido; `pattern` es el compás de 8 corcheas más común
    (DOWN, UP o REST en cada lugar) y `unit` los segundos de una corchea de la grilla."""

    times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    is_down: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    unit: float = 0.0
    pattern: tuple[str, ...] = ()

    def __len__(self) -> int:
        return len(self.times)


def strum_unit(times: np.ndarray) -> float:
    """La corchea de la grilla: la mediana entre ataques, partida o doblada hasta caer en un tempo común."""
    gaps = np.diff(times)
    gaps = gaps[gaps > ONSET_TOLERANCE_SECONDS]
    unit = float(np.median(gaps)) if len(gaps) else MAX_STRUM_UNIT_SECONDS
    while unit > MAX_STRUM_UNIT_SECONDS:
        unit /= 2
    while unit < MIN_STRUM_UNIT_SECONDS:
        unit *= 2
    return unit


def build_strums(notes: StringNotes, pattern_mode: str) -> StrumStrokes:
    """El rasgueo sugerido (VIS-21): un golpe por ataque de 2 notas o más. `suggested` baja en las corcheas pares de
    la grilla y sube en las impares (la mano va y viene siempre); `down` es todo abajo; `alternate`, abajo y arriba
    por turno."""
    chord_events = [event for event in range(notes.event_count) if len(notes.event_notes(event)) >= 2]
    if len(chord_events) < 2:
        return StrumStrokes()
    times = notes.event_starts[chord_events]
    unit = strum_unit(times)
    slots = np.rint((times - times[0]) / unit).astype(np.int64)
    if pattern_mode == "down":
        is_down = np.ones(len(times), dtype=bool)
    elif pattern_mode == "alternate":
        is_down = np.arange(len(times)) % 2 == 0
    else:
        is_down = slots % 2 == 0
    bars: dict[int, list[str]] = {}
    for slot, down in zip(slots, is_down, strict=False):
        bar = bars.setdefault(int(slot) // STRUM_SLOTS_PER_BAR, [REST] * STRUM_SLOTS_PER_BAR)
        bar[int(slot) % STRUM_SLOTS_PER_BAR] = DOWN if down else UP
    pattern = Counter(tuple(bar) for bar in bars.values()).most_common(1)[0][0]
    return StrumStrokes(times, is_down, unit, pattern)
