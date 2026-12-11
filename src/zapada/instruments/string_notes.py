"""A part's notes placed on a string instrument, for the F9a viewers (VIS-10, VIS-13, VIS-19, VIS-21, VIS-24). No
interface: numpy and the F3 fingering algorithms.

- Fretted strings: string and fret of the tablature (`tablature.build_tab_notes`, VIS-11 Viterbi) with the chosen
  tuning, capo and neck zone, and the finger of each note according to the hand position
  (`instruments.fretted.hand_positions`, one finger per fret).
- Bowed strings: position and finger from `instruments.bowed.assign_bowed` over the top line (the highest note of
  each attack; an attack that enters below a higher note that keeps sounding is not played, and a new note cuts
  the one that was sounding). A section (TRN-06) brings chords: of the other notes of the attack, the highest one
  that falls on the next lower neighboring string with the hand in the same position is played as a double stop;
  it starts with the top one and lasts no longer than it. The rest is not played and counts as dropped.

Both shift by octaves what does not fit the instrument (VIS-06) and keep how many octaves to report it. The time
queries (what sounds, the current attack, the following ones) are binary searches over the arrays, so they cost the
same at any point of the work. The ukulele strum (VIS-21) comes from the chord attacks.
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

# Degrees by distance in semitones from the root, for the Intervals mode and the bass function.
INTERVAL_LABELS = ("R", "b2", "2", "b3", "3", "4", "b5", "5", "#5", "6", "b7", "7")
MIN_CHORD_PITCH_CLASSES = 3
CHORD_LOOKAHEAD_EVENTS = 24  # attacks looked at backward (current chord) and forward (the next one)
# Strum: the grid unit is the median between chord attacks, brought to an eighth note of a common tempo.
MIN_STRUM_UNIT_SECONDS = 0.15
MAX_STRUM_UNIT_SECONDS = 0.6
STRUM_SLOTS_PER_BAR = 8
DOWN, UP, REST = "down", "up", "rest"


@dataclass(frozen=True)
class StringNotes:
    """Notes placed on the strings, sorted by start. `strings` is the string index in the tuning (0 the lowest on guitar
    and bass sheets); `frets` is the absolute fret (fretted) or the semitones from the open string (bowed); `fingers`
    is the finger (0 open); `hand_positions` is the fret of finger 1 (fretted) or the hand position (bowed, 0 open).
    `event_starts` and `event_first` mark the attacks: the notes of attack `e` go from `event_first[e]` to
    `event_first[e + 1]`."""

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
        """The notes sounding at the instant (they started and have not ended)."""
        last = int(np.searchsorted(self.starts, seconds, side="right"))
        first = int(np.searchsorted(self.starts, seconds - self.longest, side="left"))
        candidates = np.arange(first, last)
        return candidates[self.ends[first:last] > seconds]

    def current_event(self, seconds: float) -> int:
        """The last attack that started (-1 before the first)."""
        return int(np.searchsorted(self.event_starts, seconds, side="right")) - 1

    def upcoming_events(self, seconds: float, count: int) -> range:
        """The `count` attacks that start after the instant."""
        first = int(np.searchsorted(self.event_starts, seconds, side="right"))
        return range(first, min(self.event_count, first + count))

    def event_pitches(self, event: int) -> tuple[int, ...]:
        return tuple(int(pitch) for pitch in self.pitches[self.event_notes(event)])


def _events_of(starts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Start and first note of each attack (notes that start less than ONSET_TOLERANCE_SECONDS after the first)."""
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
    """The notes on a fretted neck: string, fret, finger and hand position."""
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
    """The top line on a bowed string instrument, with its double stops: string, position and finger of each note. In
    each attack the line's note goes first and then its double stop, with the same start."""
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
    # The notes of an attack start together, at the first one: this way each attack is more than ONSET_TOLERANCE_SECONDS
    # from the next and _finish groups them again the same.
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
    """The attacks of the top line and the end of each note of the line (`ends` with the cuts).

    An attack whose highest note enters while a higher note of the line sounds is not played (it is another voice,
    lower); otherwise the attack follows the line and cuts the note that was sounding."""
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
    """The note of `below` (from high to low) that is played together with the top one: the first that falls on the next
    lower neighboring string, open or with the hand in the same position (the 1st if the top one goes open)."""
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
    """The work's notes that give the harmony (the main source: the piano or the mix), sorted by start and already
    transposed, to read the chord that accompanies the bass (VIS-13)."""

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
    """The chord of a set of pitches (None if it has fewer than 3 pitch classes)."""
    if len({pitch % 12 for pitch in pitches}) < MIN_CHORD_PITCH_CLASSES:
        return None
    return read_chord(pitches)


def chord_at(notes: StringNotes, seconds: float) -> ChordReading | None:
    """The chord that sounds: what sounds at the instant or, in an arpeggio or a melody, the last attack with a chord
    (of the previous CHORD_LOOKAHEAD_EVENTS)."""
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
    """The chord that sounds as soon as an attack starts: its notes and those that keep sounding (in an arpeggio, the
    chord is built with the previous notes that keep sounding)."""
    moment = float(notes.event_starts[event]) + ONSET_TOLERANCE_SECONDS
    return read_chord_of(tuple(sorted(int(pitch) for pitch in notes.pitches[notes.sounding(moment)])))


def next_chord(notes: StringNotes, seconds: float, current: ChordReading | None) -> tuple[int, ChordReading] | None:
    """The next attack with a chord different from the current one (within the next CHORD_LOOKAHEAD_EVENTS), or None."""
    for event in notes.upcoming_events(seconds, CHORD_LOOKAHEAD_EVENTS):
        reading = chord_at_event(notes, event)
        if reading is not None and (current is None or reading.symbol != current.symbol):
            return event, reading
    return None


def interval_label(midi: int, chord: ChordReading | None) -> str:
    """The degree of the note in the chord ("R", "3", "b7"...), or empty without a chord."""
    if chord is None or chord.root is None:
        return ""
    for spelled, role in zip(chord.spelled, chord.roles, strict=True):
        if spelled.midi % 12 == midi % 12 and role:
            return role
    return INTERVAL_LABELS[(midi - chord.root.midi) % 12]


@dataclass(frozen=True)
class StrumStrokes:
    """Strum hits: one per chord attack, with its direction; `pattern` is the most common bar of 8 eighth notes (DOWN,
    UP or REST in each place) and `unit` the seconds of a grid eighth note."""

    times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    is_down: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=bool))
    unit: float = 0.0
    pattern: tuple[str, ...] = ()

    def __len__(self) -> int:
        return len(self.times)


def strum_unit(times: np.ndarray) -> float:
    """The grid eighth note: the median between attacks, halved or doubled until it falls on a common tempo."""
    gaps = np.diff(times)
    gaps = gaps[gaps > ONSET_TOLERANCE_SECONDS]
    unit = float(np.median(gaps)) if len(gaps) else MAX_STRUM_UNIT_SECONDS
    while unit > MAX_STRUM_UNIT_SECONDS:
        unit /= 2
    while unit < MIN_STRUM_UNIT_SECONDS:
        unit *= 2
    return unit


def build_strums(notes: StringNotes, pattern_mode: str) -> StrumStrokes:
    """The suggested strum (VIS-21): one hit per attack of 2 notes or more. `suggested` goes down on the even grid
    eighth notes and up on the odd ones (the hand always goes back and forth); `down` is all down; `alternate`, down
    and up in turn."""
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
