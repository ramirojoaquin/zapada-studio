"""Completes the MusicXML music21 writes so it opens well and sounds right in MuseScore and other notation programs:

- the part list: each part's name and abbreviation, its `<score-instrument>` with the MusicXML 4.0 standard sound, its
  `<midi-instrument>` with the General MIDI program (or, for percussion, one instrument per stroke with its General
  MIDI key on channel 10), volume and pan, and the brackets and braces of the score order;
- the notes of a percussion staff point to their instrument, a 1-line staff says so, a transposing instrument carries
  `<transpose>`, a keyboard its 8va and 8vb lines and a fretted part its tablature staff;
- the page (A4 or Letter), the staff size, the title, the subtitle and the credit line;
- in a part score, the runs of empty bars as multi-measure rests.
"""
from __future__ import annotations

import copy
import re
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

from omr_tools.score_writer import StaffSpec
from zapada.score.percussion_notation import KIT_STAFF
from zapada.score.score_plan import PERCUSSION_CHANNEL, part_groups

TENTHS = 40
PAPER_SIZES_MM = {"a4": (210.0, 297.0), "letter": (215.9, 279.4)}
MARGIN_MM = 12.0
TOP_MARGIN_MM = 12.0
FULL_SCORE_STAFF_MM = 5.6
PART_STAFF_MM = 7.0
MAX_FRET = 24
TAB_FIRST_VOICE = 5  # the tablature staff copies voice 1 as voice 5, voice 2 as 6
SOFTWARE = "Zapada Studio"
MIDI_CHANNELS = [channel for channel in range(1, 17) if channel != PERCUSSION_CHANNEL]
DOCTYPE = ('<!DOCTYPE score-partwise PUBLIC "-//Recordare//DTD MusicXML 4.0 Partwise//EN" '
           '"http://www.musicxml.org/dtds/partwise.dtd">')
STEP_NAMES = "CDEFGAB"
SHARP_NAMES = ("C", 0), ("C", 1), ("D", 0), ("D", 1), ("E", 0), ("F", 0), ("F", 1), ("G", 0), ("G", 1), ("A", 0), \
    ("A", 1), ("B", 0)
ATTRIBUTE_ORDER = ("footnote", "level", "divisions", "key", "time", "staves", "part-symbol", "instruments", "clef",
                   "staff-details", "transpose", "for-part", "directive", "measure-style")
NOTE_ORDER = ("grace", "cue", "chord", "pitch", "unpitched", "rest", "duration", "tie", "instrument", "footnote",
              "level", "voice", "type", "dot", "accidental", "time-modification", "stem", "notehead", "notehead-text",
              "staff", "beam", "notations", "lyric", "play", "listen")


@dataclass(frozen=True)
class Layout:
    """The page and the texts: `paper` a4 or letter, `is_part` a part score (bigger staves, multi-measure rests)."""

    paper: str
    title: str
    subtitle: str
    credit: str
    composer: str = ""
    is_part: bool = False


def _child(parent: ElementTree.Element, tag: str, text: str | None = None, **attributes: str) -> ElementTree.Element:
    element = ElementTree.SubElement(parent, tag, {name.replace("_", "-"): value for name, value in attributes.items()})
    if text is not None:
        element.text = text
    return element


def _sort_children(element: ElementTree.Element, order: tuple[str, ...]) -> None:
    children = list(element)
    ranked = sorted(range(len(children)), key=lambda index: (order.index(children[index].tag)
                                                             if children[index].tag in order else len(order), index))
    for child in children:
        element.remove(child)
    for index in ranked:
        element.append(children[index])


def _transpose_element(semitones: int) -> ElementTree.Element:
    """`<transpose>` for an instrument whose sound is `semitones` from what it reads (B flat trumpet: -2)."""
    octaves, chromatic = divmod(semitones, 12) if semitones >= 0 else (-((-semitones) // 12), -((-semitones) % 12))
    diatonic_by_chromatic = {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3, 7: 4, 8: 5, 9: 5, 10: 6, 11: 6}
    diatonic = diatonic_by_chromatic[abs(chromatic)] * (1 if chromatic >= 0 else -1)
    element = ElementTree.Element("transpose")
    _child(element, "diatonic", str(diatonic))
    _child(element, "chromatic", str(chromatic))
    if octaves:
        _child(element, "octave-change", str(octaves))
    return element


class ScoreFinisher:
    """Rewrites the music21 tree with the staves of `staves` (one per `<part>`, in order)."""

    def __init__(self, root: ElementTree.Element, staves: list[StaffSpec], layout: Layout,
                 ottavas: dict[int, list[tuple[int, int, int, str]]],
                 chords: dict[int, dict[int, list[tuple[Fraction, str]]]] | None = None,
                 tempos: dict[int, float] | None = None) -> None:
        self.root = root
        self.staves = staves
        self.layout = layout
        self.ottavas = ottavas
        self.chords = chords or {}
        self.tempos = tempos or {}
        self.parts = root.findall("part")
        if len(self.parts) != len(staves):
            raise ValueError(f"music21 wrote {len(self.parts)} parts for {len(staves)} staves")

    def finish(self) -> ElementTree.Element:
        self._header()
        self._part_list()
        for index, (part, staff) in enumerate(zip(self.parts, self.staves, strict=True)):
            part.set("id", f"P{index + 1}")
            self._clean_part(part)
            self._first_attributes(part, staff)
            if staff.percussion is not None:
                self._percussion_instruments(part, index, staff)
            if staff.planned.has_tablature and staff.staff_count == 1:
                self._tablature(part, staff)
            if index in self.chords:
                self._harmonies(part, self.chords[index])
            for staff_number, first, last, direction in self.ottavas.get(index, []):
                self._ottava(part, staff_number, first, last, direction)
            if index == 0:
                self._playback_tempos(part)
            if self.layout.is_part:
                self._multiple_rests(part)
            self._pickup(part)
        return self.root

    # Header, page and credits ---------------------------------------------------------------------------------------

    def _header(self) -> None:
        root = self.root
        root.set("version", "4.0")
        for tag in ("work", "movement-number", "movement-title", "identification", "defaults", "credit"):
            for element in root.findall(tag):
                root.remove(element)
        header = []
        work = ElementTree.Element("work")
        _child(work, "work-title", self.layout.title)
        header.append(work)
        identification = ElementTree.Element("identification")
        if self.layout.composer:
            _child(identification, "creator", self.layout.composer, type="composer")
        encoding = _child(identification, "encoding")
        _child(encoding, "software", SOFTWARE)
        _child(encoding, "encoding-date", date.today().isoformat())
        header.append(identification)
        header.append(self._defaults())
        header.extend(self._credits())
        for position, element in enumerate(header):
            root.insert(position, element)

    def _page_tenths(self) -> tuple[float, float, float]:
        millimeters = PART_STAFF_MM if self.layout.is_part else FULL_SCORE_STAFF_MM
        width, height = PAPER_SIZES_MM[self.layout.paper]
        return width * TENTHS / millimeters, height * TENTHS / millimeters, MARGIN_MM * TENTHS / millimeters

    def _defaults(self) -> ElementTree.Element:
        millimeters = PART_STAFF_MM if self.layout.is_part else FULL_SCORE_STAFF_MM
        width, height, margin = self._page_tenths()
        defaults = ElementTree.Element("defaults")
        scaling = _child(defaults, "scaling")
        _child(scaling, "millimeters", f"{millimeters:.2f}")
        _child(scaling, "tenths", str(TENTHS))
        page = _child(defaults, "page-layout")
        _child(page, "page-height", f"{height:.0f}")
        _child(page, "page-width", f"{width:.0f}")
        margins = _child(page, "page-margins", type="both")
        for tag in ("left-margin", "right-margin", "top-margin", "bottom-margin"):
            _child(margins, tag, f"{margin:.0f}")
        system = _child(defaults, "system-layout")
        system_margins = _child(system, "system-margins")
        _child(system_margins, "left-margin", "0")
        _child(system_margins, "right-margin", "0")
        _child(system, "system-distance", "110" if self.layout.is_part else "90")
        _child(system, "top-system-distance", "170" if self.layout.is_part else "150")
        staff_layout = _child(defaults, "staff-layout")
        _child(staff_layout, "staff-distance", "65" if self.layout.is_part else "55")
        return defaults

    def _credits(self) -> list[ElementTree.Element]:
        width, height, margin = self._page_tenths()
        texts = [("title", self.layout.title, width / 2, height - margin, "22", "center", "top"),
                 ("subtitle", self.layout.subtitle, width / 2, height - margin - 75, "14", "center", "top")]
        if self.layout.composer:
            texts.append(("composer", self.layout.composer, width - margin, height - margin - 120, "11", "right",
                          "bottom"))
        texts.append(("rights", self.layout.credit, width / 2, margin * 0.6, "8", "center", "bottom"))
        credits = []
        for credit_type, text, x, y, size, justify, valign in texts:
            if not text:
                continue
            credit = ElementTree.Element("credit", page="1")
            _child(credit, "credit-type", credit_type)
            _child(credit, "credit-words", text, default_x=f"{x:.0f}", default_y=f"{y:.0f}", font_size=size,
                   justify=justify, valign=valign)
            credits.append(credit)
        return credits

    # Part list ----------------------------------------------------------------------------------------------------

    def _part_list(self) -> None:
        old = self.root.find("part-list")
        part_list = ElementTree.Element("part-list")
        groups = part_groups([staff.family for staff in self.staves])
        starts = {group.first: (number, group) for number, group in enumerate(groups, 1)}
        stops = {group.last: (number, group) for number, group in enumerate(groups, 1)}
        channels = iter(MIDI_CHANNELS * 4)
        for index, staff in enumerate(self.staves):
            if index in starts:
                number, group = starts[index]
                element = _child(part_list, "part-group", type="start", number=str(number))
                _child(element, "group-symbol", group.symbol)
                _child(element, "group-barline", "yes")
            part_list.append(self._score_part(index, staff, channels))
            if index in stops:
                _child(part_list, "part-group", type="stop", number=str(stops[index][0]))
        position = list(self.root).index(old)
        self.root.remove(old)
        self.root.insert(position, part_list)

    def _score_part(self, index: int, staff: StaffSpec, channels) -> ElementTree.Element:
        part_id = f"P{index + 1}"
        score_part = ElementTree.Element("score-part", id=part_id)
        _child(score_part, "part-name", staff.name)
        if staff.abbreviation:
            _child(score_part, "part-abbreviation", staff.abbreviation)
        planned = staff.planned
        if staff.percussion is not None:
            instruments = self._percussion_instrument_list(index, staff)
            for instrument_id, name, sound, _key in instruments:
                score_instrument = _child(score_part, "score-instrument", id=instrument_id)
                _child(score_instrument, "instrument-name", name)
                _child(score_instrument, "instrument-sound", sound)
            for instrument_id, _name, _sound, playback in instruments:
                midi = _child(score_part, "midi-instrument", id=instrument_id)
                _child(midi, "midi-channel", str(PERCUSSION_CHANNEL))
                _child(midi, "midi-unpitched", str(playback + 1))
                _child(midi, "volume", str(planned.volume))
                _child(midi, "pan", str(planned.pan))
            return score_part
        instrument_id = f"{part_id}-I1"
        score_instrument = _child(score_part, "score-instrument", id=instrument_id)
        _child(score_instrument, "instrument-name", staff.name)
        _child(score_instrument, "instrument-sound", planned.sound)
        midi = _child(score_part, "midi-instrument", id=instrument_id)
        _child(midi, "midi-channel", str(next(channels)))
        _child(midi, "midi-program", str(planned.gm_program + 1))
        _child(midi, "volume", str(planned.volume))
        _child(midi, "pan", str(planned.pan))
        return score_part

    def _percussion_instrument_list(self, index: int, staff: StaffSpec) -> list[tuple[str, str, str, int]]:
        """(id, name, sound, General MIDI key) of each distinct stroke of a percussion staff: one per place and
        notehead."""
        seen: dict[tuple[int, str], tuple[str, str, str, int]] = {}
        for stroke in staff.percussion.strokes:
            place = (stroke.position, stroke.notehead)
            if place not in seen:
                number = len(seen) + 1
                name = staff.name if staff.percussion.id != KIT_STAFF or len(staff.percussion.strokes) == 1 \
                    else f"{staff.name} {number}"
                seen[place] = (f"P{index + 1}-X{number}", name, stroke.sound, stroke.playback_note)
        return list(seen.values())

    # Parts --------------------------------------------------------------------------------------------------------

    @staticmethod
    def _clean_part(part: ElementTree.Element) -> None:
        """Drops the instrument references and MIDI sounds music21 wrote: the part list says them now."""
        for measure in part.findall("measure"):
            for note in measure.findall("note"):
                for instrument in note.findall("instrument"):
                    note.remove(instrument)
            for element in list(measure):
                if element.tag == "sound" and element.find("midi-instrument") is not None:
                    measure.remove(element)
                if element.tag == "direction":
                    for sound in element.findall("sound"):
                        for midi in sound.findall("midi-instrument"):
                            sound.remove(midi)
                if element.tag == "attributes":
                    for instruments in element.findall("instruments"):
                        element.remove(instruments)

    def _first_attributes(self, part: ElementTree.Element, staff: StaffSpec) -> None:
        attributes = part.find("measure").find("attributes")
        for tag in ("transpose", "staff-details"):
            for element in attributes.findall(tag):
                attributes.remove(element)
        if staff.percussion is not None and staff.percussion.lines != 5:
            details = _child(attributes, "staff-details")
            _child(details, "staff-lines", str(staff.percussion.lines))
        transposition = staff.planned.part.transposition
        if transposition and staff.percussion is None:
            attributes.append(_transpose_element(transposition))
        _sort_children(attributes, ATTRIBUTE_ORDER)

    def _percussion_instruments(self, part: ElementTree.Element, index: int, staff: StaffSpec) -> None:
        by_place = {}
        instruments = iter(self._percussion_instrument_list(index, staff))
        for stroke in staff.percussion.strokes:
            place = (stroke.display_step, stroke.display_octave, stroke.notehead)
            if place not in by_place:
                by_place[place] = None
        ids = {}
        for stroke in staff.percussion.strokes:
            key = (stroke.position, stroke.notehead)
            if key not in ids:
                ids[key] = next(instruments)[0]
        place_ids = {(stroke.display_step, str(stroke.display_octave), stroke.notehead): ids[(stroke.position,
                                                                                               stroke.notehead)]
                     for stroke in staff.percussion.strokes}
        for note in part.iter("note"):
            unpitched = note.find("unpitched")
            if unpitched is None:
                continue
            notehead = note.find("notehead")
            place = (unpitched.findtext("display-step"), unpitched.findtext("display-octave"),
                     notehead.text if notehead is not None else "normal")
            instrument_id = place_ids.get(place)
            if instrument_id is not None:
                _child(note, "instrument", id=instrument_id)
                _sort_children(note, NOTE_ORDER)

    def _ottava(self, part: ElementTree.Element, staff_number: int, first: int, last: int, direction: str) -> None:
        measures = part.findall("measure")
        for index, shift_type in ((first, direction), (last, "stop")):
            measure = measures[index]
            element = ElementTree.Element("direction", placement="above" if direction == "down" else "below")
            direction_type = _child(element, "direction-type")
            _child(direction_type, "octave-shift", type=shift_type, size="8", number="1")
            if part.find("measure/attributes/staves") is not None:
                _child(element, "staff", str(staff_number))
            if shift_type == "stop":
                measure.append(element)
            else:
                position = next((position for position, child in enumerate(measure) if child.tag == "note"),
                                len(measure))
                measure.insert(position, element)

    def _harmonies(self, part: ElementTree.Element, by_bar: dict[int, list[tuple[Fraction, str]]]) -> None:
        """A chord symbol above the staff at each chord change, before the note it sounds with."""
        divisions = int(part.find("measure/attributes/divisions").text)
        for index, measure in enumerate(part.findall("measure")):
            for offset, symbol in by_bar.get(index, []):
                harmony = harmony_element(symbol)
                if harmony is None:
                    continue
                target = int(offset * divisions)
                position, start = _note_at(measure, target)
                if start != target:
                    _child(harmony, "offset", str(target - start))
                measure.insert(position, harmony)

    def _playback_tempos(self, part: ElementTree.Element) -> None:
        """The playback tempo of each bar (`tempos`, by bar index) as a `<sound tempo>` at the start of the bar, on the
        first part only (a tempo applies to the whole score). A written tempo mark plays the playback tempo in effect,
        so it does not pull the score away from the recording."""
        current = None
        for index, measure in enumerate(part.findall("measure")):
            current = self.tempos.get(index, current)
            if current is None:
                continue
            value = f"{current:g}"
            sounds = [sound for direction in measure.findall("direction")
                      for sound in direction.findall("sound") if sound.get("tempo") is not None]
            for sound in sounds:
                sound.set("tempo", value)
            if index in self.tempos and not sounds:
                children = list(measure)
                position = next((place for place, child in enumerate(children)
                                 if child.tag not in ("print", "attributes")), len(children))
                measure.insert(position, ElementTree.Element("sound", {"tempo": value}))

    @staticmethod
    def _pickup(part: ElementTree.Element) -> None:
        first = part.find("measure")
        if first is not None and first.get("number") == "0":
            first.set("implicit", "yes")

    @staticmethod
    def _is_empty(measure: ElementTree.Element) -> bool:
        notes = measure.findall("note")
        return bool(notes) and all(note.find("rest") is not None for note in notes) and \
            measure.find("direction") is None and measure.find("harmony") is None

    def _multiple_rests(self, part: ElementTree.Element) -> None:
        """Each run of 2 or more empty bars (with no time change, mark or text inside) becomes one multi-measure
        rest."""
        measures = part.findall("measure")
        index = 0
        while index < len(measures):
            end = index
            while end < len(measures) and self._is_empty(measures[end]) and (
                    end == index or measures[end].find("attributes") is None):
                end += 1
            if end - index >= 2:
                attributes = measures[index].find("attributes")
                if attributes is None:
                    attributes = ElementTree.Element("attributes")
                    measures[index].insert(0, attributes)
                style = _child(attributes, "measure-style")
                _child(style, "multiple-rest", str(end - index))
                _sort_children(attributes, ATTRIBUTE_ORDER)
                index = end
            else:
                index = max(end, index + 1)

    def _tablature(self, part: ElementTree.Element, staff: StaffSpec) -> None:
        """A second staff with the tablature of the notes: each note on the highest string that reaches it."""
        tuning = sorted(staff.planned.tuning)
        attributes = part.find("measure").find("attributes")
        _child(attributes, "staves", "2")
        for clef_element in attributes.findall("clef"):
            clef_element.set("number", "1")
        tab_clef = _child(attributes, "clef", number="2")
        _child(tab_clef, "sign", "TAB")
        _child(tab_clef, "line", "5")
        details = _child(attributes, "staff-details", number="2")
        _child(details, "staff-lines", str(len(tuning)))
        for line, open_pitch in enumerate(tuning, 1):
            step, alter = SHARP_NAMES[open_pitch % 12]
            staff_tuning = _child(details, "staff-tuning", line=str(line))
            _child(staff_tuning, "tuning-step", step)
            if alter:
                _child(staff_tuning, "tuning-alter", str(alter))
            _child(staff_tuning, "tuning-octave", str(open_pitch // 12 - 1))
        _sort_children(attributes, ATTRIBUTE_ORDER)
        for measure in part.findall("measure"):
            for note in measure.findall("note"):
                _child(note, "staff", "1")
                _sort_children(note, NOTE_ORDER)
            for voice_number, notes in enumerate(_voice_runs(measure), TAB_FIRST_VOICE):
                total = sum(int(note.findtext("duration") or 0) for note in notes if note.find("chord") is None)
                backup = _child(measure, "backup")
                _child(backup, "duration", str(total))
                self._tab_notes(measure, notes, tuning, str(voice_number))

    @staticmethod
    def _tab_notes(measure: ElementTree.Element, notes: list[ElementTree.Element], tuning: list[int],
                   voice_number: str) -> None:
        """Copies of the notes of one voice on the tablature staff: the notes of a chord, highest first, each on the
        highest free string that reaches it within `MAX_FRET` (one out of reach shows no number); stems and rests are
        hidden, as the staff above carries the rhythm."""
        places: dict[int, tuple[int | None, int]] = {}
        for chord_notes in _chords(notes):
            used: set[int] = set()
            pitched = [(_pitch_number(note.find("pitch")), id(note)) for note in chord_notes]
            for midi, key in sorted((each for each in pitched if each[0] is not None), reverse=True):
                places[key] = _string_and_fret(midi, tuning, used)
        for note in notes:
            copied = copy.deepcopy(note)
            for tag in ("lyric", "accidental", "beam", "stem", "notehead"):
                for element in copied.findall(tag):
                    copied.remove(element)
            copied.find("staff").text = "2"
            voice = copied.find("voice")
            if voice is not None:
                voice.text = voice_number
            if copied.find("rest") is not None:
                copied.set("print-object", "no")
            else:
                _child(copied, "stem", "none")
            string, fret = places.get(id(note), (None, 0))
            if string is not None:
                notations = copied.find("notations")
                technical = _child(notations if notations is not None else _child(copied, "notations"), "technical")
                _child(technical, "string", str(string))
                _child(technical, "fret", str(fret))
            _sort_children(copied, NOTE_ORDER)
            measure.append(copied)


def _chords(notes: list[ElementTree.Element]) -> list[list[ElementTree.Element]]:
    """The notes grouped by chord: a note without `<chord>` starts a group."""
    groups: list[list[ElementTree.Element]] = []
    for note in notes:
        if note.find("chord") is None or not groups:
            groups.append([])
        groups[-1].append(note)
    return groups


def _voice_runs(measure: ElementTree.Element) -> list[list[ElementTree.Element]]:
    """The notes of each voice of a measure: the runs of notes between `<backup>` elements."""
    runs: list[list[ElementTree.Element]] = [[]]
    for child in list(measure):
        if child.tag == "backup":
            runs.append([])
        elif child.tag == "note":
            runs[-1].append(child)
    return [run for run in runs if run]


def _note_at(measure: ElementTree.Element, target: int) -> tuple[int, int]:
    """Where in the measure (child index) the first note of staff 1 that starts at or after `target` divisions is, and
    where it starts; the end of the measure when there is none."""
    position = 0
    last_start = 0
    for child_index, child in enumerate(list(measure)):
        if child.tag == "backup":
            break
        if child.tag != "note" or child.find("chord") is not None:
            continue
        if position >= target:
            return child_index, position
        last_start = position
        position += int(child.findtext("duration") or 0)
    return len(measure), max(position, last_start)


CHORD_KINDS = {"": "major", "m": "minor", "7": "dominant", "maj7": "major-seventh", "m7": "minor-seventh",
               "dim": "diminished", "dim7": "diminished-seventh", "aug": "augmented", "+": "augmented",
               "m7b5": "half-diminished", "sus4": "suspended-fourth", "sus2": "suspended-second", "6": "major-sixth",
               "m6": "minor-sixth", "9": "dominant-ninth", "maj9": "major-ninth", "m9": "minor-ninth",
               "mmaj7": "major-minor", "5": "power"}
CHORD_SYMBOL = re.compile(r"^([A-G])([#b]?)([^/]*)(?:/([A-G])([#b]?))?$")


def harmony_element(symbol: str) -> ElementTree.Element | None:
    """A chord symbol of the app (`C#m7`, `F/A`, `Bbmaj7`) as a MusicXML `<harmony>`; None if it is not one."""
    match = CHORD_SYMBOL.match(symbol.strip())
    if match is None:
        return None
    root_step, root_accidental, suffix, bass_step, bass_accidental = match.groups()
    harmony = ElementTree.Element("harmony", placement="above")
    root = _child(harmony, "root")
    _child(root, "root-step", root_step)
    if root_accidental:
        _child(root, "root-alter", "1" if root_accidental == "#" else "-1")
    kind = CHORD_KINDS.get(suffix)
    kind_element = _child(harmony, "kind", kind or "other")
    kind_element.set("text", suffix)
    if bass_step:
        bass = _child(harmony, "bass")
        _child(bass, "bass-step", bass_step)
        if bass_accidental:
            _child(bass, "bass-alter", "1" if bass_accidental == "#" else "-1")
    return harmony


def _pitch_number(pitch: ElementTree.Element | None) -> int | None:
    if pitch is None:
        return None
    step = pitch.findtext("step")
    alter = int(float(pitch.findtext("alter") or 0))
    octave = int(pitch.findtext("octave"))
    natural = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[step]
    return (octave + 1) * 12 + natural + alter


def _string_and_fret(midi: int, tuning: list[int], used: set[int]) -> tuple[int | None, int]:
    """The highest free string that reaches the note within `MAX_FRET` (MusicXML string 1 is the highest)."""
    for position in range(len(tuning) - 1, -1, -1):
        string = len(tuning) - position
        if string not in used and tuning[position] <= midi <= tuning[position] + MAX_FRET:
            used.add(string)
            return string, midi - tuning[position]
    return None, 0


def finish_musicxml(musicxml: bytes, staves: list[StaffSpec], layout: Layout,
                    ottavas: dict[int, list[tuple[int, int, int, str]]],
                    chords: dict[int, dict[int, list[tuple[Fraction, str]]]] | None = None,
                    tempos: dict[int, float] | None = None) -> bytes:
    """The finished MusicXML document, with its XML declaration and the MusicXML 4.0 doctype; `tempos` is the playback
    tempo by bar index."""
    root = ElementTree.fromstring(musicxml)
    ScoreFinisher(root, staves, layout, ottavas, chords, tempos).finish()
    ElementTree.indent(root, space="  ")
    body = ElementTree.tostring(root, encoding="unicode")
    return f'<?xml version="1.0" encoding="UTF-8"?>\n{DOCTYPE}\n{body}\n'.encode()


def engraving_copy(musicxml: bytes) -> bytes:
    """The MusicXML MuseScore engraves the PDF from: without the General MIDI keys of the percussion instruments.
    MuseScore 4 draws an unpitched note whose instrument has a MIDI key with the notehead of its own drum set for that
    key (a normal head for maracas or a cowbell) instead of the one written; the PDF has no sound, so the keys are
    left out there and the noteheads written (x, triangle) are drawn."""
    return re.sub(rb"\s*<midi-unpitched>\d+</midi-unpitched>", b"", musicxml)
