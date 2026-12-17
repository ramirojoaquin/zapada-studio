"""Fingering lines of the wind and bellows viewers, without interface:
what is played on each note of a part read on an instrument of the catalog.

Each viewer reads the part on an instrument of its family:

- Keys (`woodwind`): saxophones, flutes, quena, clarinets, oboe, English horn and bassoon, with the fingering table of
  the instrument (data/fingerings). A note the table does not cover (oboe and English horn from written C#6, bassoon
  from Eb4, the altissimo) or that the table marks as doubtful is shown as such: a fingering is never made up.
- Valves (`valves`) and Slide (`slide`): the brass, by harmonic series (`instruments.brass`).
- Harmonica (`harmonica`): hole, blow (`4`) or draw (`-4`) and bends, in the suggested or chosen key.
- Bandoneon (`bandoneon`): button, hand and bellows direction by lowest cost path (`instruments.bandoneon`).
- Button accordion (`button-accordion`): row and button of the C or B system by shortest hand distance path
  (`instruments.button_accordion`).
- Piano accordion (`piano-accordion`): the keys of the treble keyboard for the right hand and the Stradella bass
  buttons for the left (`instruments.stradella`).

Winds play one note at a time: from a part with chords the highest of each attack remains (the melody), cut where the
next one starts. The bandoneon and the accordions play chords and read every note. Before fingering, each note is
shifted by the app transposition and, if it does not fit the instrument, by octaves.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import cache, lru_cache

import numpy as np

from zapada.app.viewers.note_index import HAND_LEFT, HAND_RIGHT
from zapada.instruments import bandoneon, brass, button_accordion, harmonica, stradella, woodwind
from zapada.instruments.bandoneon import BandoneonChoice
from zapada.instruments.brass import BrassFingering
from zapada.instruments.button_accordion import AccordionButton
from zapada.instruments.catalog import load_catalog
from zapada.instruments.fingering_tables import WoodwindFingering
from zapada.instruments.harmonica import HarmonicaOption
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range
from zapada.instruments.stradella import StradellaButton
from zapada.separation.curated_tracks import HEAD_INSTRUMENTS
from zapada.transcription.glides import GlidePaths

WOODWIND_VIEWER = "woodwind"
VALVES_VIEWER = "valves"
SLIDE_VIEWER = "slide"
HARMONICA_VIEWER = "harmonica"
BANDONEON_VIEWER = "bandoneon"
BUTTON_ACCORDION_VIEWER = "button-accordion"
PIANO_ACCORDION_VIEWER = "piano-accordion"
FINGERING_VIEWERS = (WOODWIND_VIEWER, VALVES_VIEWER, SLIDE_VIEWER, HARMONICA_VIEWER, BANDONEON_VIEWER,
                     BUTTON_ACCORDION_VIEWER, PIANO_ACCORDION_VIEWER)
# Viewers that play chords and light every sounding button, with their button tablature and their approach cues.
BUTTON_VIEWERS = (BANDONEON_VIEWER, BUTTON_ACCORDION_VIEWER, PIANO_ACCORDION_VIEWER)
# Instrument each viewer reads a part with when it is not of its family (the B flat trumpet by default).
DEFAULT_INSTRUMENT = {VALVES_VIEWER: "trumpet-bb", SLIDE_VIEWER: "trombone-tenor",
                      HARMONICA_VIEWER: "diatonic-harmonica", BANDONEON_VIEWER: "bandoneon",
                      BUTTON_ACCORDION_VIEWER: "button-accordion", PIANO_ACCORDION_VIEWER: "piano-accordion"}
SAXOPHONES = HEAD_INSTRUMENTS["saxophone"]
BANDONEON_LAYOUT = "bandoneon_142"
BUTTON_ACCORDION_INSTRUMENT = "button-accordion"
PIANO_ACCORDION_INSTRUMENT = "piano-accordion"
ONSET_TOLERANCE_SECONDS = 0.03
# Options saved per work in view.json (`stage.viewer_options`).
OPTION_INSTRUMENT = "instrument"
OPTION_PITCH = "pitch"
OPTION_KEY = "key"
OPTION_SYSTEM = "system"
OPTION_ROWS = "rows"
# The harmonic number of each brass note, written beside its valves or position in the roll (a lip guide).
OPTION_HARMONICS = "harmonics"
HARMONICS_ON = "on"
HARMONICS_VIEWERS = (VALVES_VIEWER, SLIDE_VIEWER)
PITCH_WRITTEN = "written"
PITCH_CONCERT = "concert"
PITCH_MODES = (PITCH_WRITTEN, PITCH_CONCERT)


@dataclass(frozen=True)
class WoodwindStep:
    """A note on a woodwind: the sounding pitch (with the app transposition), the one played already inside the
    range, the written one, the shifted octaves and the fingering of the table (None if the table does not cover it)."""

    sounding: int
    shown: int
    written: int
    octaves: int
    fingering: WoodwindFingering | None
    alternates: int = 0

    @property
    def is_covered(self) -> bool:
        return self.fingering is not None


@dataclass(frozen=True)
class BrassStep:
    """A note on a brass: pitches as in `WoodwindStep`, the suggested valves or position and the other combinations
    that give the same note."""

    sounding: int
    shown: int
    written: int
    octaves: int
    fingering: BrassFingering | None
    alternates: tuple[BrassFingering, ...] = ()

    @property
    def is_covered(self) -> bool:
        return self.fingering is not None


@dataclass(frozen=True)
class HarmonicaStep:
    """A note on the harmonica: the suggested hole (None if no hole gives it in that key) and the others."""

    sounding: int
    shown: int
    octaves: int
    option: HarmonicaOption | None
    alternates: tuple[HarmonicaOption, ...] = ()

    @property
    def is_covered(self) -> bool:
        return self.option is not None


@dataclass(frozen=True)
class BandoneonNote:
    """A note of the bandoneon: the sounding pitch, the one played (inside the range) and the chosen button."""

    sounding: int
    shown: int
    octaves: int
    choice: BandoneonChoice


@dataclass(frozen=True)
class BandoneonStep:
    """An attack of the bandoneon (a note or a chord of both hands) and the bellows direction."""

    notes: tuple[BandoneonNote, ...]
    direction: str

    @property
    def is_covered(self) -> bool:
        return bool(self.notes)


@dataclass(frozen=True)
class ButtonAccordionNote:
    """A note of the button accordion: the sounding pitch, the one played (inside the range), the chosen button and
    the other buttons that give it (empty with 3 rows)."""

    sounding: int
    shown: int
    octaves: int
    button: AccordionButton
    alternatives: tuple[AccordionButton, ...]


@dataclass(frozen=True)
class ButtonAccordionStep:
    """An attack of the button accordion (a note or a chord)."""

    notes: tuple[ButtonAccordionNote, ...]

    @property
    def is_covered(self) -> bool:
        return bool(self.notes)


@dataclass(frozen=True)
class PianoAccordionNote:
    """A note of the piano accordion: on the right hand (`button` None) a key of the treble keyboard, with the
    sounding pitch, the one played (inside the range) and the shifted octaves; on the left a Stradella bass button,
    with the lowest note it plays as the sounding and played pitch."""

    sounding: int
    shown: int
    octaves: int
    button: StradellaButton | None = None

    @property
    def is_left(self) -> bool:
        return self.button is not None


@dataclass(frozen=True)
class PianoAccordionStep:
    """An attack of the piano accordion: the keys of the right hand (lowest first) and then the bass buttons of the
    left."""

    notes: tuple[PianoAccordionNote, ...]

    @property
    def is_covered(self) -> bool:
        return bool(self.notes)


FingeringStep = WoodwindStep | BrassStep | HarmonicaStep | BandoneonStep | ButtonAccordionStep | PianoAccordionStep


@dataclass(frozen=True)
class FingeringLine:
    """The steps of a part on an instrument, sorted by start. `octave_shift` is the most common shift of the notes
    that did not fit (0 if none); `uncovered`, how many notes were left without fingering (outside the table, without
    a hole in that key or without a button). On the bandoneon `note_starts` and `note_ends` are per note, to light
    every button sounding at once."""

    starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    steps: tuple[FingeringStep, ...] = ()
    octave_shift: int = 0
    uncovered: int = 0
    note_starts: np.ndarray = field(default_factory=lambda: np.zeros(0))
    note_ends: np.ndarray = field(default_factory=lambda: np.zeros(0))
    note_steps: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=np.int32))
    glides: GlidePaths = field(default_factory=GlidePaths)

    def __len__(self) -> int:
        return len(self.steps)

    def sounding_index(self, seconds: float) -> int:
        """The step sounding at `seconds` (the last one started, if they overlap), or -1."""
        position = int(np.searchsorted(self.starts, seconds, side="right")) - 1
        if position >= 0 and seconds < self.ends[position]:
            return position
        return -1

    def next_index(self, seconds: float) -> int:
        """The first step starting after `seconds`, or -1."""
        position = int(np.searchsorted(self.starts, seconds, side="right"))
        return position if position < len(self.steps) else -1

    def sounding_notes(self, seconds: float) -> tuple[tuple[int, int], ...]:
        """Bandoneon: (step, note of the step) of the notes sounding at `seconds`, even if they come from earlier
        attacks (a bass held while the melody moves)."""
        if not len(self.note_starts):
            return ()
        sounding = np.flatnonzero((self.note_starts <= seconds) & (seconds < self.note_ends))
        pairs = []
        for position in sounding:
            step = int(self.note_steps[position])
            first = int(np.searchsorted(self.note_steps, step, side="left"))
            pairs.append((step, int(position) - first))
        return tuple(pairs)


def is_valve_brass(instrument: Instrument) -> bool:
    return instrument.family == "brass" and instrument.valves is not None


def is_slide_brass(instrument: Instrument) -> bool:
    return instrument.family == "brass" and instrument.slide_positions is not None


def is_bandoneon(instrument: Instrument) -> bool:
    return instrument.layout == BANDONEON_LAYOUT


@cache
def viewer_instruments(viewer: str) -> tuple[Instrument, ...]:
    """The instruments each viewer can read with (those of its family: adding an instrument sheet adds it without
    code)."""
    catalog = load_catalog()
    if viewer == WOODWIND_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("woodwind") if instrument.fingering_table)
    if viewer == VALVES_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("brass") if is_valve_brass(instrument))
    if viewer == SLIDE_VIEWER:
        return tuple(instrument for instrument in catalog.by_family("brass") if is_slide_brass(instrument))
    if viewer == HARMONICA_VIEWER:
        return catalog.by_family("harmonica")
    if viewer == BANDONEON_VIEWER:
        return tuple(instrument for instrument in catalog.instruments if is_bandoneon(instrument))
    if viewer == BUTTON_ACCORDION_VIEWER:
        return (catalog.get(BUTTON_ACCORDION_INSTRUMENT),)
    if viewer == PIANO_ACCORDION_VIEWER:
        return (catalog.get(PIANO_ACCORDION_INSTRUMENT),)
    raise ValueError(f"unknown fingering viewer: {viewer!r}")


def fingering_viewer_for(instrument: Instrument) -> str | None:
    """The native fingering viewer of an instrument (None if none reads it)."""
    for viewer in FINGERING_VIEWERS:
        if any(candidate.id == instrument.id for candidate in viewer_instruments(viewer)):
            return viewer
    return None


@dataclass(frozen=True)
class ResolvedInstrument:
    """The instrument the viewer reads the part with, whether it is a suggestion of the app (the saxophone type) and
    whether that suggestion heard the timbre of the track."""

    instrument: Instrument
    is_suggested: bool = False
    is_timbre_heard: bool = False


# Pitches and harmonic centroids of the measured notes of the track (zapada.audio.note_brightness), or None.
BrightnessReader = Callable[[], tuple[np.ndarray, np.ndarray] | None]


def resolve_instrument(viewer: str, part_instrument: str, chosen: str, sounding: np.ndarray,
                       read_brightness: BrightnessReader | None = None) -> ResolvedInstrument:
    """The one chosen in the bar if it belongs to this viewer; otherwise that of the part if it belongs to this
    viewer and is not a saxophone; otherwise, on Keys the saxophone that best covers the register of the part and,
    if `read_brightness` measures the track, sounds like it (suggestion, editable), and on the others the default
    one. The track is only read when a saxophone is suggested."""
    candidates = {instrument.id: instrument for instrument in viewer_instruments(viewer)}
    if chosen in candidates:
        return ResolvedInstrument(candidates[chosen])
    if part_instrument in candidates and part_instrument not in SAXOPHONES:
        return ResolvedInstrument(candidates[part_instrument])
    if viewer == WOODWIND_VIEWER:
        saxophones = [candidates[identifier] for identifier in SAXOPHONES if identifier in candidates]
        brightness = read_brightness() if read_brightness is not None and len(sounding) else None
        scores = woodwind.timbre_scores(*brightness, saxophones) if brightness is not None else {}
        suggestions = woodwind.suggest_saxophones([int(midi) for midi in sounding], saxophones,
                                                  scores.__getitem__ if scores else None)
        if suggestions:
            return ResolvedInstrument(candidates[suggestions[0].instrument_id], is_suggested=True,
                                      is_timbre_heard=bool(scores))
        if part_instrument in candidates:
            return ResolvedInstrument(candidates[part_instrument])
        return ResolvedInstrument(saxophones[0])
    return ResolvedInstrument(candidates[DEFAULT_INSTRUMENT[viewer]])


def melody_notes(starts: np.ndarray, ends: np.ndarray,
                 pitches: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """One note per attack, the highest (attacks less than 30 ms after the previous go together), cut where the next
    one starts: what a single voice instrument plays."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    if not len(starts):
        return starts, ends, pitches
    order = np.argsort(starts, kind="stable")
    sorted_starts = starts[order]
    is_new = np.ones(len(order), dtype=bool)
    is_new[1:] = np.diff(sorted_starts) > ONSET_TOLERANCE_SECONDS
    group_firsts = np.flatnonzero(is_new)
    group_ends = np.append(group_firsts[1:], len(order))
    chosen = np.array([order[first + int(np.argmax(pitches[order[first:last]]))]
                       for first, last in zip(group_firsts, group_ends, strict=False)], dtype=np.int64)
    melody_starts = sorted_starts[group_firsts]
    melody_ends = ends[chosen].copy()
    melody_ends[:-1] = np.minimum(melody_ends[:-1], melody_starts[1:])
    return melody_starts, melody_ends, pitches[chosen]


def most_common_shift(octaves: list[int]) -> int:
    moved = [value for value in octaves if value]
    return Counter(moved).most_common(1)[0][0] if moved else 0


def _fit(sounding: int, low: int, high: int) -> tuple[int, int, bool]:
    """(pitch played, shifted octaves, whether it fits in some octave)."""
    fit = fit_to_range(sounding, low, high)
    return fit.midi, fit.octaves, fit.adjustment is not RangeAdjustment.NO_FIT


def build_woodwind_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """The melody of the part on a woodwind with the main fingering of its table."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    steps, octaves = [], []
    fingerings_by_midi: dict[int, tuple[WoodwindFingering, ...]] = {}
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
        if shown not in fingerings_by_midi:
            fingerings_by_midi[shown] = woodwind.woodwind_fingerings(instrument, shown) if fits else ()
        options = fingerings_by_midi[shown]
        steps.append(WoodwindStep(sounding, shown, woodwind.written_from_sounding(instrument, shown), shifted,
                                  options[0] if options else None, max(0, len(options) - 1)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


@lru_cache(maxsize=512)
def brass_fingerings(instrument: Instrument, sounding_midi: int) -> tuple[BrassFingering, ...]:
    """Valves or slide positions that give the note on that brass, the suggested one first."""
    if instrument.valves is not None:
        return brass.piston_fingerings(sounding_midi, instrument.harmonic_base, instrument.valves,
                                       instrument.trigger_base)
    return brass.slide_fingerings(sounding_midi, instrument.harmonic_base)


def build_brass_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """The melody of the part on a brass: valves (trumpet, horn, tuba...) or slide position (trombones). The
    alternatives do not repeat the valves or position of the suggested one."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    steps, octaves = [], []
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
        options = brass_fingerings(instrument, shown) if fits else ()
        primary = options[0] if options else None
        alternates = []
        seen = {(primary.valves, primary.slide_position, primary.trigger)} if primary else set()
        for option in options[1:]:
            place = (option.valves, option.slide_position, option.trigger)
            if place not in seen:
                seen.add(place)
                alternates.append(option)
        steps.append(BrassStep(sounding, shown, shown - instrument.transposition, shifted, primary,
                               tuple(alternates)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


def harmonica_range(instrument: Instrument, key_name: str) -> tuple[int, int]:
    """The range of the instrument (written for the harmonica in C) shifted to the key."""
    offset = harmonica.key_offset(key_name)
    return instrument.range_low + offset, instrument.range_high + offset


def suggest_key(instrument: Instrument, sounding: np.ndarray) -> str:
    """The harmonica key that plays the most melody notes without bends (C without notes)."""
    if not len(sounding):
        return harmonica.KEY_NAMES[0]
    return harmonica.suggest_harmonica_key([int(midi) for midi in sounding], instrument.layout)[0]


def _choose_hole(options: tuple[HarmonicaOption, ...], previous_hole: int | None) -> HarmonicaOption:
    """Without bend or slide before with; among those, the hole closest to the previous one (and the lowest)."""

    def cost(option: HarmonicaOption) -> tuple:
        distance = abs(option.hole - previous_hole) if previous_hole is not None else 0
        return option.is_bend, option.slide, distance, option.hole

    return min(options, key=cost)


def build_harmonica_line(starts, ends, pitches, instrument: Instrument, key_name: str,
                         transpose: int = 0) -> FingeringLine:
    """The melody on a harmonica in that key: hole, blow or draw and bend (diatonic only)."""
    line_starts, line_ends, line_pitches = melody_notes(starts, ends, pitches)
    low, high = harmonica_range(instrument, key_name)
    steps, octaves = [], []
    options_by_midi: dict[int, tuple[HarmonicaOption, ...]] = {}
    previous_hole = None
    for pitch in line_pitches:
        sounding = int(pitch) + transpose
        shown, shifted, fits = _fit(sounding, low, high)
        if shown not in options_by_midi:
            options_by_midi[shown] = (harmonica.harmonica_options(shown, key_name, instrument.layout)
                                      if fits else ())
        options = options_by_midi[shown]
        chosen = _choose_hole(options, previous_hole) if options else None
        if chosen is not None:
            previous_hole = chosen.hole
        steps.append(HarmonicaStep(sounding, shown, shifted, chosen,
                                   tuple(option for option in options if option != chosen)))
        octaves.append(shifted)
    return FingeringLine(line_starts, line_ends, tuple(steps), most_common_shift(octaves),
                         sum(1 for step in steps if not step.is_covered))


@lru_cache(maxsize=1)
def bandoneon_pitches() -> frozenset[int]:
    """The pitches some button of the 142 voice bandoneon gives, opening or closing."""
    return frozenset(midi for button in bandoneon.load_layout() for midi in (button.open_midi, button.close_midi))


def _onset_groups(starts: np.ndarray) -> list[np.ndarray]:
    """Positions of the notes grouped by attack (less than 30 ms after the previous), in start order."""
    order = np.argsort(starts, kind="stable")
    if not len(order):
        return []
    is_new = np.ones(len(order), dtype=bool)
    is_new[1:] = np.diff(starts[order]) > ONSET_TOLERANCE_SECONDS
    return np.split(order, np.flatnonzero(is_new)[1:])


def _chord_events(starts, ends, pitches, instrument: Instrument, transpose: int, is_playable):
    """The attacks of the part with all their notes (chords included) already inside the range of the instrument and
    of what it plays (`is_playable(pitch)`): ((start, end, [(position, sounding, played, octaves)]), ...), the
    shifted octaves and how many notes were left without a button."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    pitches = np.asarray(pitches, dtype=np.int32)
    events: list[tuple[float, float, list[tuple[int, int, int, int]]]] = []
    octaves: list[int] = []
    uncovered = 0
    for group in _onset_groups(starts):
        notes = []
        seen: set[int] = set()
        for position in sorted(group, key=lambda index: pitches[index]):
            sounding = int(pitches[position]) + transpose
            shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
            if shown in seen:
                continue
            if not fits or not is_playable(shown):
                uncovered += 1
                continue
            seen.add(shown)
            notes.append((int(position), sounding, shown, shifted))
            octaves.append(shifted)
        if notes:
            events.append((float(starts[group].min()), float(ends[group].max()), notes))
    return events, octaves, uncovered


def _chord_line(starts, ends, events, steps, octaves, uncovered) -> FingeringLine:
    """The line of a chord instrument: one step per attack and the starts and ends of each note."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    note_starts, note_ends, note_steps = [], [], []
    for step_index, (_, _, notes) in enumerate(events):
        for position, _, _, _ in notes:
            note_starts.append(starts[position])
            note_ends.append(ends[position])
            note_steps.append(step_index)
    return FingeringLine(np.array([start for start, _, _ in events], dtype=np.float64),
                         np.array([end for _, end, _ in events], dtype=np.float64), tuple(steps),
                         most_common_shift(octaves), uncovered, np.array(note_starts, dtype=np.float64),
                         np.array(note_ends, dtype=np.float64), np.array(note_steps, dtype=np.int32))


def build_bandoneon_line(starts, ends, pitches, instrument: Instrument, transpose: int = 0) -> FingeringLine:
    """All the notes of the part (with chords) on the bandoneon: button, hand and direction of each with the lowest
    cost path, and the bellows direction of each attack (that of most of its notes)."""
    existing = bandoneon_pitches()
    events, octaves, uncovered = _chord_events(starts, ends, pitches, instrument, transpose, existing.__contains__)
    choices = iter(bandoneon.assign_bandoneon([shown for _, _, notes in events for _, _, shown, _ in notes]))
    steps = []
    for _, _, notes in events:
        step_notes = tuple(BandoneonNote(sounding, shown, shifted, next(choices))
                           for _, sounding, shown, shifted in notes)
        directions = Counter(note.choice.chosen.direction for note in step_notes)
        steps.append(BandoneonStep(step_notes, directions.most_common(1)[0][0]))
    return _chord_line(starts, ends, events, steps, octaves, uncovered)


def build_button_accordion_line(starts, ends, pitches, instrument: Instrument, system: str, row_count: int,
                                transpose: int = 0) -> FingeringLine:
    """All the notes of the part (with chords) on the button accordion of the given system and rows: the button of
    each note with the shortest hand distance path."""
    pitch_range = range(button_accordion.LOWEST_MIDI, button_accordion.HIGHEST_MIDI + 1)
    events, octaves, uncovered = _chord_events(starts, ends, pitches, instrument, transpose, pitch_range.__contains__)
    choices = iter(button_accordion.assign_buttons(
        [shown for _, _, notes in events for _, _, shown, _ in notes], system, row_count))
    steps = []
    for _, _, notes in events:
        step_notes = []
        for _, sounding, shown, shifted in notes:
            button, alternatives = next(choices)
            step_notes.append(ButtonAccordionNote(sounding, shown, shifted, button, alternatives))
        steps.append(ButtonAccordionStep(tuple(step_notes)))
    return _chord_line(starts, ends, events, steps, octaves, uncovered)


def left_hand_mask(pitches: np.ndarray, hands: np.ndarray | None, treble_low: int) -> np.ndarray:
    """The notes the left hand plays on the piano accordion: those of the left hand if the part has both (the hand
    split of its notes, editable in the piano hands editor); otherwise those below the treble keyboard (`treble_low`,
    already transposed)."""
    if hands is not None and len(hands) == len(pitches):
        hands = np.asarray(hands)
        if np.any(hands == HAND_LEFT) and np.any(hands == HAND_RIGHT):
            return hands == HAND_LEFT
    return np.asarray(pitches) < treble_low


def build_piano_accordion_line(starts, ends, pitches, instrument: Instrument, hands: np.ndarray | None = None,
                               transpose: int = 0) -> FingeringLine:
    """All the notes of the part (with chords) on the piano accordion: the right hand on the keys of the treble
    keyboard (shifted by octaves into its range) and the left on the Stradella bass buttons, one button for the notes
    it plays together (a chord button lights for its whole chord, held from its first note to its last)."""
    starts = np.asarray(starts, dtype=np.float64)
    ends = np.asarray(ends, dtype=np.float64)
    sounding_pitches = np.asarray(pitches, dtype=np.int32) + transpose
    is_left = left_hand_mask(sounding_pitches, hands, instrument.range_low)
    groups = _onset_groups(starts)
    left_groups = [[int(position) for position in group if is_left[position]] for group in groups]
    presses = iter(stradella.assign_stradella([[int(sounding_pitches[position]) for position in group]
                                               for group in left_groups]))
    step_starts, step_ends, steps, octaves = [], [], [], []
    note_starts, note_ends, note_steps = [], [], []
    uncovered = 0
    for group, left in zip(groups, left_groups, strict=True):
        notes: list[PianoAccordionNote] = []
        times: list[tuple[float, float]] = []
        seen: set[int] = set()
        for position in sorted((int(position) for position in group if not is_left[position]),
                               key=lambda index: sounding_pitches[index]):
            sounding = int(sounding_pitches[position])
            shown, shifted, fits = _fit(sounding, instrument.range_low, instrument.range_high)
            if not fits:
                uncovered += 1
                continue
            if shown in seen:
                continue
            seen.add(shown)
            notes.append(PianoAccordionNote(sounding, shown, shifted))
            times.append((float(starts[position]), float(ends[position])))
            octaves.append(shifted)
        for button, played in next(presses):
            members = [left[index] for index in played]
            lowest = min(int(sounding_pitches[position]) for position in members)
            notes.append(PianoAccordionNote(lowest, lowest, 0, button))
            times.append((float(starts[members].min()), float(ends[members].max())))
        if not notes:
            continue
        step_index = len(steps)
        steps.append(PianoAccordionStep(tuple(notes)))
        step_starts.append(float(starts[group].min()))
        step_ends.append(float(ends[group].max()))
        for start, end in times:
            note_starts.append(start)
            note_ends.append(end)
            note_steps.append(step_index)
    return FingeringLine(np.array(step_starts, dtype=np.float64), np.array(step_ends, dtype=np.float64), tuple(steps),
                         most_common_shift(octaves), uncovered, np.array(note_starts, dtype=np.float64),
                         np.array(note_ends, dtype=np.float64), np.array(note_steps, dtype=np.int32))


def sounding_melody(starts, ends, pitches, transpose: int = 0) -> np.ndarray:
    """The sounding pitches of the melody of the part (to suggest the saxophone or the harmonica key)."""
    return melody_notes(starts, ends, pitches)[2] + transpose

