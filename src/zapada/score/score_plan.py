"""The plan of an exported score: which parts it carries, in which order and groups, and how each one is written and
sounds (target instrument, octave fitted to its range, General MIDI program, MusicXML sound, volume and pan). Pure
logic, without music21: the score engine (engines/omr) writes the MusicXML from this plan.

A part is a track of the work (zapada.score.score_parts). In the export a track may be written for another instrument
(the piano part as a guitar, the voice as a flute): its notes move by whole octaves into the target's range, the ones
that still do not fit are folded in by octaves, and it takes the target's clef, transposition, notation and sound.
"""
from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from zapada.audio.instrument_sounds import instrument_sound
from zapada.instruments.catalog import load_catalog
from zapada.instruments.model import Instrument
from zapada.instruments.range_rule import RangeAdjustment, fit_to_range
from zapada.score.score_parts import (
    SCORE_FAMILY_ORDER,
    STAFF_GRAND,
    STAFF_PERCUSSION,
    ScorePart,
    build_score_part,
    known_instrument,
    order_key,
)

OCTAVE = 12
MAX_OCTAVE_SHIFT = 3
GROUP_BRACKET = "bracket"
GROUP_BRACE = "brace"
BRACKETED_FAMILIES = frozenset({"woodwind", "brass", "percussion", "voice", "bowed", "plucked", "keyboard"})
DEFAULT_VOLUME = 80
PERCUSSION_VOLUME = 75
LEAD_VOLUME = 90
# Where each family sits in the stereo image, like the seating of a band (-100 left, 100 right).
FAMILY_PAN = {"woodwind": -25, "brass": 25, "percussion": 15, "keyboard": 0, "plucked": -30, "voice": 0,
              "bowed": -15, "bass": 0, "generic": 0}
PERCUSSION_CHANNEL = 10
ABBREVIATION_MIN_LETTERS = 3
ABBREVIATION_KEEP_LETTERS = 5
VOWELS = frozenset("aeiouyáéíóúàèìòùâêîôûäëïöüãõ")
# The MusicXML 4.0 standard sound (sounds.xml of the W3C Music Notation Community Group) of each catalog sheet: what a
# notation program loads to play the part. A sheet without one takes its family's.
MUSICXML_SOUNDS = {
    "piano": "keyboard.piano", "organ": "keyboard.organ", "synthesizer": "synth.group",
    "harpsichord": "keyboard.harpsichord", "melodica": "wind.reed.melodica", "piano-accordion": "keyboard.accordion",
    "stradella-accordion": "keyboard.accordion", "button-accordion": "keyboard.accordion",
    "bandoneon": "keyboard.bandoneon", "harp": "pluck.harp", "guitar": "pluck.guitar.steel-string",
    "guitar-7-string": "pluck.guitar", "guitar-12-string": "pluck.guitar.steel-string",
    "bass-4-string": "pluck.bass.electric", "bass-5-string": "pluck.bass.electric",
    "bass-6-string": "pluck.bass.electric", "fretless-bass": "pluck.bass.fretless", "ukulele": "pluck.ukulele",
    "baritone-ukulele": "pluck.ukulele", "mandolin": "pluck.mandolin", "banjo-5-string": "pluck.banjo",
    "charango": "pluck.charango", "cuatro": "pluck.cuatro", "irish-bouzouki": "pluck.bouzouki",
    "cavaquinho": "pluck.cavaquinho", "violin": "strings.violin", "viola": "strings.viola", "cello": "strings.cello",
    "double-bass": "strings.contrabass", "flute": "wind.flutes.flute", "piccolo": "wind.flutes.flute.piccolo",
    "recorder-soprano": "wind.flutes.recorder.soprano", "recorder-sopranino": "wind.flutes.recorder.sopranino",
    "recorder-alto": "wind.flutes.recorder.alto", "recorder-tenor": "wind.flutes.recorder.tenor",
    "alto-flute": "wind.flutes.flute.alto", "bass-flute": "wind.flutes.flute.bass", "quena": "wind.flutes.quena",
    "clarinet-bb": "wind.reed.clarinet.bflat", "clarinet-a": "wind.reed.clarinet.a",
    "clarinet-eb": "wind.reed.clarinet.eflat", "bass-clarinet": "wind.reed.clarinet.bass", "oboe": "wind.reed.oboe",
    "english-horn": "wind.reed.english-horn", "bassoon": "wind.reed.bassoon",
    "contrabassoon": "wind.reed.contrabassoon", "soprano-sax": "wind.reed.saxophone.soprano",
    "alto-sax": "wind.reed.saxophone.alto", "tenor-sax": "wind.reed.saxophone.tenor",
    "baritone-sax": "wind.reed.saxophone.baritone", "trumpet-bb": "brass.trumpet.bflat", "trumpet-c": "brass.trumpet.c",
    "flugelhorn": "brass.flugelhorn", "french-horn": "brass.french-horn", "trombone-tenor": "brass.trombone.tenor",
    "bass-trombone": "brass.trombone.bass", "euphonium": "brass.euphonium", "tuba": "brass.tuba",
    "diatonic-harmonica": "wind.reed.harmonica", "chromatic-harmonica-12": "wind.reed.harmonica",
    "chromatic-harmonica-16": "wind.reed.harmonica", "timpani": "drum.timpani",
    "xylophone": "pitched-percussion.xylophone", "marimba": "pitched-percussion.marimba",
    "vibraphone": "pitched-percussion.vibraphone", "glockenspiel": "pitched-percussion.glockenspiel",
    "soprano": "voice.soprano", "mezzo-soprano": "voice.mezzo-soprano", "contralto": "voice.alto",
    "tenor": "voice.tenor", "baritone": "voice.baritone", "bass": "voice.bass", "choir": "voice.vocals",
}
FAMILY_SOUNDS = {"woodwind": "wind.group", "brass": "brass.group", "keyboard": "keyboard.piano",
                 "plucked": "pluck.guitar", "voice": "voice.vocals", "bowed": "strings.group",
                 "bass": "pluck.bass", "percussion": "drum.group", "generic": "keyboard.piano"}


@dataclass(frozen=True)
class PlannedPart:
    """A part as the export writes it. `part` is its score part (for the target instrument); `octave_shift` the
    semitones (whole octaves) its notes move to sit in the target's range; `range` the target's sounding range the
    notes that still fall out are folded into (None: no range); `has_tablature` adds a tablature staff."""

    part: ScorePart
    abbreviation: str
    octave_shift: int = 0
    range: tuple[int, int] | None = None
    gm_program: int = 0
    sound: str = ""
    volume: int = DEFAULT_VOLUME
    pan: int = 0
    has_tablature: bool = False
    tuning: tuple[int, ...] = ()

    @property
    def track(self) -> str:
        return self.part.track

    @property
    def is_percussion(self) -> bool:
        return self.part.staff == STAFF_PERCUSSION

    @property
    def is_grand_staff(self) -> bool:
        return self.part.staff == STAFF_GRAND

    def fit_pitch(self, pitch: int) -> int:
        """The pitch a note is written at for this part: moved by the part's octave shift and folded into range."""
        shifted = pitch + self.octave_shift
        if self.range is None:
            return shifted
        fit = fit_to_range(shifted, *self.range)
        return fit.midi if fit.adjustment != RangeAdjustment.NO_FIT else shifted


@dataclass(frozen=True)
class PartGroup:
    """Consecutive parts joined at the left of the systems: a bracket per family, a brace per keyboard."""

    first: int
    last: int
    symbol: str
    family: str


def best_octave_shift(pitches: Sequence[int], low: int, high: int) -> int:
    """The whole octaves that put the most notes inside [low, high]; on a tie the smallest move, and on another tie the
    one closest to the middle of the range."""
    if not pitches:
        return 0
    middle = (low + high) / 2
    ordered = sorted(pitches)
    median = ordered[len(ordered) // 2]

    def score(octaves: int) -> tuple[int, int, float]:
        shift = octaves * OCTAVE
        inside = sum(low <= pitch + shift <= high for pitch in pitches)
        return -inside, abs(octaves), abs(median + shift - middle)

    return OCTAVE * min(range(-MAX_OCTAVE_SHIFT, MAX_OCTAVE_SHIFT + 1), key=score)


def abbreviate_word(word: str, extra: int = 0) -> str:
    """A word cut after the consonants that follow its first vowel ("Percussion" to "Perc"), with `extra` letters more
    when that cut is taken; short words and numbers stay whole."""
    if len(word) <= ABBREVIATION_KEEP_LETTERS or not word.isalpha():
        return word
    index = 0
    while index < len(word) and word[index].lower() not in VOWELS:
        index += 1
    while index < len(word) and word[index].lower() in VOWELS:
        index += 1
    while index < len(word) and word[index].lower() not in VOWELS:
        index += 1
    cut = max(ABBREVIATION_MIN_LETTERS, min(index, len(word) - 1)) + extra
    return word if cut >= len(word) - 1 else word[:cut] + "."


def abbreviate(name: str, extra: int = 0) -> str:
    """The short name of a part for the systems after the first: each long word cut ("Lead vocals" to "Lead voc.",
    "Guitar 2" to "Guit. 2")."""
    words = re.split(r"(\s+|,)", name)
    return "".join(abbreviate_word(word, extra) if word.strip(", ") else word for word in words).strip()


def unique_abbreviations(names: Sequence[str]) -> list[str]:
    """The abbreviation of each name; two different names that would share one take longer cuts until they differ."""
    abbreviations = [abbreviate(name) for name in names]
    for extra in range(1, 12):
        owners: dict[str, set[str]] = {}
        for name, abbreviation in zip(names, abbreviations, strict=True):
            owners.setdefault(abbreviation, set()).add(name)
        clashes = {abbreviation for abbreviation, named in owners.items() if len(named) > 1}
        if not clashes:
            break
        abbreviations = [abbreviate(name, extra) if abbreviation in clashes else abbreviation
                         for name, abbreviation in zip(names, abbreviations, strict=True)]
    return abbreviations


def musicxml_sound(part: ScorePart) -> str:
    return MUSICXML_SOUNDS.get(part.instrument) or FAMILY_SOUNDS.get(part.family, FAMILY_SOUNDS["generic"])


def retarget(part: ScorePart, instrument: Instrument, name: str) -> ScorePart:
    """The same track written for another catalog instrument: its clef, staff, transposition and family."""
    is_sung = part.has_lyrics and instrument.family == "voice"
    return build_score_part(part.track, part.source, name, instrument, has_lyrics=is_sung)


def plan_part(part: ScorePart, pitches: Sequence[int], name: str = "", is_lead: bool = False,
              has_tablature: bool = False) -> PlannedPart:
    """How a part is written and sounds; `pitches` are its notes (sounding), used to fit them into the range."""
    instrument = known_instrument(part.instrument) if part.instrument else None
    part = replace(part, name=name or part.name)
    is_percussion = part.staff == STAFF_PERCUSSION
    sound_range = None
    shift = 0
    if instrument is not None and instrument.range_low is not None and not is_percussion:
        sound_range = (instrument.range_low, instrument.range_high)
        shift = best_octave_shift(pitches, *sound_range)
    gm_program = 0 if is_percussion else instrument_sound(part.instrument, part.family).gm_program
    volume = PERCUSSION_VOLUME if is_percussion else LEAD_VOLUME if is_lead else DEFAULT_VOLUME
    tuning = instrument.strings if instrument is not None and has_tablature else ()
    return PlannedPart(part=part, abbreviation=abbreviate(part.name), octave_shift=shift, range=sound_range,
                       gm_program=gm_program, sound=musicxml_sound(part), volume=volume,
                       pan=FAMILY_PAN.get(part.family, 0), has_tablature=bool(tuning), tuning=tuning)


def plan_score(parts: Sequence[ScorePart], pitches: dict[str, list[int]], names: dict[str, str] | None = None,
               targets: dict[str, str] | None = None, tablature: Sequence[str] = (),
               lead_track: str = "") -> list[PlannedPart]:
    """The planned parts in score order. `targets` writes a track for another catalog instrument; `names` are the
    names in the person's language; `tablature` the tracks that add a tablature staff (fretted instruments only)."""
    catalog = load_catalog()
    planned = []
    for part in parts:
        name = (names or {}).get(part.track, "")
        target_id = (targets or {}).get(part.track)
        if target_id and target_id != part.instrument:
            part = retarget(part, catalog.get(target_id), name or catalog.get(target_id).name)
        planned.append(plan_part(part, pitches.get(part.track, []), name, part.track == lead_track,
                                 part.track in tablature))
    abbreviations = unique_abbreviations([entry.part.name for entry in planned])
    planned = [replace(entry, abbreviation=abbreviation) for entry, abbreviation in zip(planned, abbreviations,
                                                                                         strict=True)]
    return sorted(planned, key=lambda entry: score_order(entry.part))


def score_order(part: ScorePart) -> tuple:
    instrument = known_instrument(part.instrument) if part.instrument else None
    if instrument is None:
        return len(SCORE_FAMILY_ORDER), False, 0, part.track
    return (SCORE_FAMILY_ORDER.index(part.family) if part.family in SCORE_FAMILY_ORDER else len(SCORE_FAMILY_ORDER),
            *order_key(instrument, part.track)[1:])


def part_groups(staff_families: Sequence[str]) -> list[PartGroup]:
    """The brackets of a score from the family of each `<part>` in order: a bracket around each run of 2 or more parts
    of a bracketed family."""
    groups = []
    start = 0
    for index in range(1, len(staff_families) + 1):
        if index == len(staff_families) or staff_families[index] != staff_families[start]:
            family = staff_families[start]
            if index - start >= 2 and family in BRACKETED_FAMILIES:
                groups.append(PartGroup(start, index - 1, GROUP_BRACKET, family))
            start = index
    return groups
