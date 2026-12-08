"""Modo de espera ("wait mode") sin Qt: agrupa las notas de la mano que se practica en acordes, decide cuándo la
reproducción debe parar, compara lo que toca el usuario con lo esperado, cuenta aciertos y errores por mano y
reparte la mano que no se practica hacia la salida MIDI.

La altura esperada es la que se ve en pantalla: la de la nota más la transposición."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from enum import Enum

import numpy as np

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.audio.midi_io import NoteEvent

CHORD_WINDOW_SECONDS = 0.05
DEFAULT_TOLERANCE_SECONDS = 0.03
MIN_TOLERANCE_SECONDS = 0.01
MAX_TOLERANCE_SECONDS = 0.2
JUMP_BACK_SECONDS = 0.15
JUMP_FORWARD_SECONDS = 1.0
WAIT_DRIFT_SECONDS = 0.25
DEFAULT_VELOCITY = 80
MIDI_HIGHEST = 127


class HandChoice(Enum):
    BOTH = "both"
    RIGHT = "right"
    LEFT = "left"


def practiced_mask(hands: np.ndarray, choice: HandChoice) -> np.ndarray:
    """Notas que se practican: ambas manos (también las de mano desconocida) o solo la elegida."""
    if choice == HandChoice.RIGHT:
        return hands == HAND_RIGHT
    if choice == HandChoice.LEFT:
        return hands == HAND_LEFT
    return np.ones(len(hands), dtype=bool)


@dataclass(frozen=True)
class Chord:
    """Notas que empiezan juntas (dentro de CHORD_WINDOW_SECONDS); `hands` va en el mismo orden que `pitches`."""

    time: float
    pitches: tuple[int, ...]
    hands: tuple[int, ...]

    @property
    def hand(self) -> int:
        """La mano con más notas en el acorde (a igual cantidad, la derecha): a ella se le cuentan los errores."""
        counts = Counter(self.hands)
        return min(counts, key=lambda code: (-counts[code], code))


def build_chords(starts: np.ndarray, pitches: np.ndarray, hands: np.ndarray, choice: HandChoice) -> list[Chord]:
    """Acordes de la mano elegida, en orden de tiempo; las notas llegan ordenadas por inicio."""
    chords: list[Chord] = []
    group_time = 0.0
    group: dict[int, int] = {}
    for position in np.flatnonzero(practiced_mask(hands, choice)).tolist():
        start = float(starts[position])
        if group and start - group_time > CHORD_WINDOW_SECONDS:
            chords.append(_close_chord(group_time, group))
            group = {}
        if not group:
            group_time = start
        group.setdefault(int(pitches[position]), int(hands[position]))
    if group:
        chords.append(_close_chord(group_time, group))
    return chords


def _close_chord(time: float, group: dict[int, int]) -> Chord:
    ordered = sorted(group)
    return Chord(time, tuple(ordered), tuple(group[pitch] for pitch in ordered))


@dataclass
class HandStats:
    hits: int = 0
    wrong: int = 0
    chords_ok: int = 0
    chords_total: int = 0

    @property
    def chord_accuracy(self) -> float | None:
        """Porcentaje de acordes tocados completos, sin notas de más y dentro de la tolerancia; None si no hubo."""
        return None if self.chords_total == 0 else 100.0 * self.chords_ok / self.chords_total

    @property
    def accuracy(self) -> float | None:
        """Porcentaje de aciertos sobre aciertos más errores; None si todavía no se tocó nada."""
        total = self.hits + self.wrong
        return None if total == 0 else 100.0 * self.hits / total


@dataclass
class Stats:
    """Aciertos y errores por mano (código de `note_index`)."""

    by_hand: dict[int, HandStats] = field(default_factory=dict)

    def record_hit(self, hand: int) -> None:
        self.by_hand.setdefault(hand, HandStats()).hits += 1

    def record_wrong(self, hand: int) -> None:
        self.by_hand.setdefault(hand, HandStats()).wrong += 1

    def record_chord(self, hand: int, is_ok: bool) -> None:
        stats = self.by_hand.setdefault(hand, HandStats())
        stats.chords_total += 1
        stats.chords_ok += int(is_ok)

    def hand(self, hand: int) -> HandStats:
        return self.by_hand.get(hand, HandStats())

    def total(self) -> HandStats:
        return HandStats(sum(item.hits for item in self.by_hand.values()),
                         sum(item.wrong for item in self.by_hand.values()),
                         sum(item.chords_ok for item in self.by_hand.values()),
                         sum(item.chords_total for item in self.by_hand.values()))

    def is_empty(self) -> bool:
        return not self.by_hand

    def copy(self) -> Stats:
        return Stats({hand: HandStats(item.hits, item.wrong, item.chords_ok, item.chords_total) for hand, item in self.by_hand.items()})


class PressKind(Enum):
    IDLE = "idle"
    HIT = "hit"
    WRONG = "wrong"


@dataclass(frozen=True)
class PressResult:
    kind: PressKind
    is_chord_done: bool = False
    is_pass_done: bool = False
    is_chord_ok: bool = False


class WaitTracker:
    """Estado de la espera: qué acorde viene, si se está esperando y qué teclas del acorde ya se tocaron.

    `advance_to(t)` se llama con cada posición de reproducción y devuelve el acorde en que hay que parar; `press`
    con cada nota encendida del teclado. Un loop A-B limita los acordes a los de su tramo; al volver de B a A
    (o ante cualquier salto) el cursor se reubica solo."""

    def __init__(self) -> None:
        self.transpose = 0
        self.tolerance_seconds = DEFAULT_TOLERANCE_SECONDS
        self.streak = 0
        self.best_streak = 0
        self.waiting: Chord | None = None
        self.stats = Stats()
        self.pass_stats = Stats()
        self.last_pass: Stats | None = None
        self._chords: list[Chord] = []
        self._active: list[Chord] = []
        self._bounds: tuple[float, float] | None = None
        self._matched: set[int] = set()
        self._first_press: float | None = None
        self._last_press: float | None = None
        self._has_wrong = False
        self._cursor = 0
        self._previous: float | None = None

    def set_tolerance(self, seconds: float) -> None:
        """Tolerancia del loop: margen de entrada al tramo y separación máxima entre las notas de un acorde."""
        self.tolerance_seconds = min(MAX_TOLERANCE_SECONDS, max(MIN_TOLERANCE_SECONDS, seconds))
        self._refresh_active()

    def set_chords(self, chords: list[Chord]) -> None:
        self._chords = chords
        self._refresh_active()

    def set_bounds(self, bounds: tuple[float, float] | None) -> None:
        self._bounds = bounds
        self._refresh_active()

    def set_transpose(self, semitones: int) -> None:
        self.transpose = semitones
        self._matched.clear()

    def _refresh_active(self) -> None:
        if self._bounds is None:
            self._active = self._chords
        else:
            start, end = self._bounds
            self._active = [chord for chord in self._chords if start - self.tolerance_seconds <= chord.time < end]
        self.waiting = None
        self._clear_chord()
        self._previous = None
        self._cursor = 0

    def _clear_chord(self) -> None:
        self._matched.clear()
        self._first_press = None
        self._last_press = None
        self._has_wrong = False

    def has_chords(self) -> bool:
        return bool(self._active)

    def expected_pitches(self) -> dict[int, int]:
        """Altura mostrada -> mano de las notas del acorde en espera que faltan por tocar."""
        if self.waiting is None:
            return {}
        return {pitch + self.transpose: hand for pitch, hand in zip(self.waiting.pitches, self.waiting.hands, strict=True)
                if pitch + self.transpose not in self._matched}

    def next_stop_time(self) -> float | None:
        """Instante del próximo acorde en que se parará (el de espera, si lo hay); None si no queda ninguno."""
        if self.waiting is not None:
            return self.waiting.time
        return self._active[self._cursor].time if self._cursor < len(self._active) else None

    def _sync(self, seconds: float) -> None:
        times = [chord.time for chord in self._active]
        self._cursor = bisect_left(times, seconds - self.tolerance_seconds)

    def advance_to(self, seconds: float) -> Chord | None:
        """Devuelve el acorde en que la reproducción debe parar ahora, o None."""
        if self.waiting is not None:
            if abs(seconds - self.waiting.time) <= WAIT_DRIFT_SECONDS:
                return None
            self.waiting = None
            self._clear_chord()
            self._sync(seconds)
        elif self._previous is None or not (
            self._previous - JUMP_BACK_SECONDS <= seconds <= self._previous + JUMP_FORWARD_SECONDS
        ):
            self._sync(seconds)
        self._previous = seconds
        if self._cursor < len(self._active) and seconds >= self._active[self._cursor].time:
            self.waiting = self._active[self._cursor]
            self._clear_chord()
            return self.waiting
        return None

    def press(self, pitch: int, at: float | None = None) -> PressResult:
        """Una tecla tocada (`at`, en segundos de un reloj monótono, para medir la separación entre las notas del
        acorde). Solo cuenta mientras se espera un acorde; una nota de más es un error."""
        chord = self.waiting
        if chord is None:
            return PressResult(PressKind.IDLE)
        hands_by_pitch = {note + self.transpose: hand for note, hand in zip(chord.pitches, chord.hands, strict=True)}
        if pitch in self._matched:
            return PressResult(PressKind.IDLE)
        if pitch not in hands_by_pitch:
            self._has_wrong = True
            self._record_wrong(chord.hand)
            return PressResult(PressKind.WRONG)
        self._matched.add(pitch)
        if at is not None:
            self._first_press = at if self._first_press is None else self._first_press
            self._last_press = at
        self._record_hit(hands_by_pitch[pitch])
        if len(self._matched) < len(hands_by_pitch):
            return PressResult(PressKind.HIT)
        is_chord_ok = self._is_chord_in_time() and not self._has_wrong
        self._record_chord(chord.hand, is_chord_ok)
        self.waiting = None
        self._clear_chord()
        self._cursor += 1
        is_pass_done = self._cursor >= len(self._active)
        if is_pass_done:
            self.last_pass = self.pass_stats
            self.pass_stats = Stats()
        return PressResult(PressKind.HIT, True, is_pass_done, is_chord_ok)

    def _is_chord_in_time(self) -> bool:
        if self._first_press is None or self._last_press is None:
            return True
        return self._last_press - self._first_press <= self.tolerance_seconds

    def _record_chord(self, hand: int, is_ok: bool) -> None:
        self.stats.record_chord(hand, is_ok)
        self.pass_stats.record_chord(hand, is_ok)
        self.streak = self.streak + 1 if is_ok else 0
        self.best_streak = max(self.best_streak, self.streak)

    def _record_hit(self, hand: int) -> None:
        self.stats.record_hit(hand)
        self.pass_stats.record_hit(hand)

    def _record_wrong(self, hand: int) -> None:
        self.stats.record_wrong(hand)
        self.pass_stats.record_wrong(hand)

    def reset_stats(self) -> None:
        self.stats = Stats()
        self.pass_stats = Stats()
        self.last_pass = None
        self.streak = 0
        self.best_streak = 0


class AccompanimentScheduler:
    """Notas de la mano que no se practica, como notas encendidas y apagadas hacia la salida MIDI.

    Avanza con el reloj de reproducción: pausa, salto o vuelta del loop apagan todo lo que suena. `cap` es el
    instante del próximo acorde en que se parará: las notas que empiezan ahí esperan a que se reanude."""

    def __init__(self, starts: np.ndarray, ends: np.ndarray, pitches: np.ndarray, velocities: np.ndarray,
                 hands: np.ndarray, choice: HandChoice) -> None:
        mask = ~practiced_mask(hands, choice)
        self._starts = starts[mask]
        self._ends = ends[mask]
        self._pitches = pitches[mask]
        self._velocities = velocities[mask]
        self._next = 0
        self._previous: float | None = None
        self._sounding: dict[int, float] = {}

    def has_notes(self) -> bool:
        return len(self._starts) > 0

    def advance(self, now: float, is_playing: bool, transpose: int, cap: float | None = None) -> list[NoteEvent]:
        if not is_playing or self._previous is None or not (
            self._previous - JUMP_BACK_SECONDS <= now <= self._previous + JUMP_FORWARD_SECONDS
        ):
            return self._restart(now)
        events: list[NoteEvent] = []
        is_capped = cap is not None and now >= cap
        limit = cap if is_capped else now
        for pitch, end in list(self._sounding.items()):
            if end <= limit:
                events.append(NoteEvent(False, pitch, 0))
                del self._sounding[pitch]
        while self._next < len(self._starts):
            start = float(self._starts[self._next])
            if start > limit or (is_capped and start >= limit):
                break
            sent = int(self._pitches[self._next]) + transpose
            if 0 <= sent <= MIDI_HIGHEST:
                if sent in self._sounding:
                    events.append(NoteEvent(False, sent, 0))
                events.append(NoteEvent(True, sent, int(self._velocities[self._next]) or DEFAULT_VELOCITY))
                self._sounding[sent] = float(self._ends[self._next])
            self._next += 1
        self._previous = now
        return events

    def _restart(self, now: float) -> list[NoteEvent]:
        events = [NoteEvent(False, pitch, 0) for pitch in self._sounding]
        self._sounding.clear()
        self._next = int(np.searchsorted(self._starts, now, side="left"))
        self._previous = now
        return events

    def silence(self) -> list[NoteEvent]:
        """Apaga lo que suena y vuelve a esperar un reloj nuevo (al apagar el modo)."""
        events = [NoteEvent(False, pitch, 0) for pitch in self._sounding]
        self._sounding.clear()
        self._previous = None
        return events
