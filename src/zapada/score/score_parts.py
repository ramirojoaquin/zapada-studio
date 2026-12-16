"""Which parts the full score carries and how each one is written: score order, clef, transposition and staff type.
Pure logic, with no music or note files (the score engine, engines/omr, builds the MusicXML with this). Each
instrument's data comes from the catalog sheet, with no tables of its own.

Score order (SCORE_FAMILY_ORDER), the orchestral and band one: woodwinds, brass, percussion, keyboards, guitars and
other plucked strings, voices, bowed strings and the bass at the bottom. Within each group the catalog order rules and,
on a tie, the track name.

Transposition: the sheet says real sound minus written, in semitones. If it is in octaves (guitar and bass, -12), the
notes are stored at their real pitch and the clef carries the octave (8vb); otherwise (B flat clarinet, saxophones),
the part is written in its own key, with `<transpose>` in the MusicXML and the key signature shifted."""
from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from statistics import median

from zapada.audio.track_tree import name_of
from zapada.instruments.catalog import InstrumentNotFoundError, load_catalog
from zapada.instruments.model import Instrument
from zapada.transcription.track_notes import DRUM_KIT, transcription_family
from zapada.works.parts import MIX_PART, REASON_SILENT, available_parts
from zapada.works.pipeline import default_score_source
from zapada.works.work import WorkPaths

LOGGER = logging.getLogger(__name__)

SCORE_FAMILY_ORDER = ("woodwind", "brass", "percussion", "keyboard", "plucked", "voice", "bowed", "bass", "generic")
FAMILY_GROUP = {"harmonica": "woodwind", "fretted": "plucked"}
STAFF_GRAND = "grand"
STAFF_SINGLE = "single"
STAFF_PERCUSSION = "percussion"
SINGLE_STAFF_KEYBOARDS = frozenset({"melodica"})
FIXED_CLEF_SIGN = {"guitar": "G", "voice": "G", "bass": "F"}
CLEF_SPLIT_PITCH = 60  # middle C: from there upward, treble clef
ALTO_INSTRUMENTS = frozenset({"viola"})
OCTAVE = 12
LYRICS_TRACKS = ("lead_vocals", "vocals")
PIANO_TRACK = "piano"
GENERIC_FAMILY = "generic"


@dataclass(frozen=True)
class ClefSpec:
    """sign: G, F, C or percussion; line: the staff line where it falls; octave_change: 8vb is -1."""

    sign: str
    line: int
    octave_change: int = 0


@dataclass(frozen=True)
class ScorePart:
    """A part of the score. `source` is the source of its notes. `transposition` is the sheet's (real sound minus
    written) when it is not in octaves and the part is written in another key; if it is in octaves it goes in the clef
    (`clef.octave_change`) and stays 0 here."""

    track: str
    source: str
    name: str
    instrument: str
    family: str
    staff: str
    clef: ClefSpec
    transposition: int = 0
    has_lyrics: bool = False


def score_family(instrument: Instrument) -> str:
    """The score group a sheet belongs to (SCORE_FAMILY_ORDER)."""
    transcribed = transcription_family(instrument)
    if transcribed == "bass":
        return "bass"
    if transcribed == "guitar":
        return "plucked"
    return FAMILY_GROUP.get(instrument.family, instrument.family)


def split_transposition(semitones: int) -> tuple[int, int]:
    """(octaves, remaining semitones) of a sheet's transposition: -14 is (-1, -2)."""
    octaves = int(semitones / OCTAVE)
    return octaves, semitones - octaves * OCTAVE


def part_staff(instrument: Instrument) -> str:
    """The drum kit and every unpitched percussion (Latin, hand, auxiliary) go on percussion staves."""
    if instrument.id == DRUM_KIT or (instrument.family == "percussion" and not instrument.is_pitched):
        return STAFF_PERCUSSION
    if instrument.family == "keyboard" and instrument.id not in SINGLE_STAFF_KEYBOARDS:
        return STAFF_GRAND
    return STAFF_SINGLE


def written_midpoint(instrument: Instrument, pitches: list[int]) -> float | None:
    """The mean written pitch of a part: that of its range (stable even if the notes change) or, without a range, that
    of its notes."""
    if instrument.range_low is not None and instrument.range_high is not None:
        return (instrument.range_low + instrument.range_high) / 2 - instrument.transposition
    return median(pitches) - instrument.transposition if pitches else None


def clef_for(instrument: Instrument, pitches: list[int] | None = None) -> ClefSpec:
    """A part's clef. Guitar and voice go in treble, the bass in bass clef, the drums in their own clef; the rest by
    their written pitch (the viola in alto). The octave comes from the transposition when it is in octaves."""
    if part_staff(instrument) == STAFF_PERCUSSION:
        return ClefSpec("percussion", 2)
    octaves, remainder = split_transposition(instrument.transposition)
    octave_change = 0 if remainder else octaves
    sign = FIXED_CLEF_SIGN.get(transcription_family(instrument))
    if sign is None and instrument.id in ALTO_INSTRUMENTS:
        return ClefSpec("C", 3, octave_change)
    if sign is None:
        middle = written_midpoint(instrument, pitches or [])
        sign = "G" if middle is None or middle >= CLEF_SPLIT_PITCH else "F"
    return ClefSpec(sign, 2 if sign == "G" else 4, octave_change)


def order_key(instrument: Instrument, track: str) -> tuple:
    instruments = load_catalog().instruments
    catalog_index = next((index for index, entry in enumerate(instruments) if entry.id == instrument.id), 0)
    is_unpitched = instrument.family == "percussion" and not instrument.is_pitched
    return SCORE_FAMILY_ORDER.index(score_family(instrument)), is_unpitched, catalog_index, track


def build_score_part(track: str, source: str, name: str, instrument: Instrument, has_lyrics: bool = False,
                     pitches: list[int] | None = None) -> ScorePart:
    _, remainder = split_transposition(instrument.transposition)
    return ScorePart(track=track, source=source, name=name, instrument=instrument.id, family=score_family(instrument),
                     staff=part_staff(instrument), clef=clef_for(instrument, pitches),
                     transposition=instrument.transposition if remainder else 0, has_lyrics=has_lyrics)


def number_repeated_names(parts: list[ScorePart]) -> list[ScorePart]:
    """Two parts with the same name (two guitars) are numbered to tell them apart in the score."""
    totals: dict[str, int] = {}
    for part in parts:
        totals[part.name] = totals.get(part.name, 0) + 1
    seen: dict[str, int] = {}
    result = []
    for part in parts:
        if totals[part.name] > 1:
            seen[part.name] = seen.get(part.name, 0) + 1
            part = replace(part, name=f"{part.name} {seen[part.name]}")
        result.append(part)
    return result


def known_instrument(instrument_id: str | None) -> Instrument | None:
    """An instrument's sheet; None if it is unknown or no longer exists in the catalog (logged)."""
    if instrument_id is None:
        return None
    try:
        return load_catalog().get(instrument_id)
    except InstrumentNotFoundError:
        LOGGER.warning("No instrument entry %r: the part is written with no instrument", instrument_id)
        return None


def unknown_instrument_part(track: str, source: str, name: str, pitches: list[int] | None = None) -> ScorePart:
    """The part of a track whose instrument is unknown: one staff, no transposition, the clef by its notes."""
    middle = median(pitches) if pitches else None
    sign = "G" if middle is None or middle >= CLEF_SPLIT_PITCH else "F"
    return ScorePart(track=track, source=source, name=name, instrument="", family=GENERIC_FAMILY, staff=STAFF_SINGLE,
                     clef=ClefSpec(sign, 2 if sign == "G" else 4))


def select_score_parts(paths: WorkPaths) -> list[ScorePart]:
    """The parts of a work's score, in score order, each named as the track tree names it. A track is included if it
    has notes and is not muted. Without transcribed tracks (a solo piano, a MIDI) a single part remains, the piano,
    with the notes of the main source."""
    catalog = load_catalog()
    candidates = [part for part in available_parts(paths.root)
                  if part.track != MIX_PART and part.has_notes and part.reason != REASON_SILENT and not part.line]
    if not candidates:
        piano = catalog.get(PIANO_TRACK)
        return [build_score_part(PIANO_TRACK, default_score_source(paths), piano.name, piano)]
    lyric_track = next((track for track in LYRICS_TRACKS if any(part.track == track for part in candidates)), "")
    ranked = []
    for part in candidates:
        instrument = known_instrument(part.instrument)
        name = name_of(part.node).english if part.node is not None else part.name or part.track
        if instrument is None:
            ranked.append(((len(SCORE_FAMILY_ORDER), False, 0, part.track),
                           unknown_instrument_part(part.track, part.notes_source, name)))
            continue
        score_part = build_score_part(part.track, part.notes_source, name, instrument,
                                      has_lyrics=part.track == lyric_track)
        ranked.append((order_key(instrument, part.track), score_part))
    return number_repeated_names([part for _, part in sorted(ranked, key=lambda pair: pair[0])])


def is_pitched_instrument(instrument_id: str) -> bool:
    """Whether a catalog instrument plays pitches (an unknown one is taken as pitched)."""
    instrument = known_instrument(instrument_id)
    return instrument is None or instrument.is_pitched
