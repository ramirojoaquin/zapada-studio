"""The exported score in music21: one bar grid with a single meter, the work's key, each part written for its
instrument (transposition, range, clef, piano on a grand staff, percussion on drum set and 1-line staves), lyrics,
chord symbols, rehearsal marks from the song sections and tempo marks. `musicxml_finish` then completes what music21
does not write (instruments and their sounds, groups, layout, credits).

The plan of each part comes from zapada.score.score_plan; the bars from zapada.score.meter; the rhythm spelling from
zapada.score.rhythm_spelling."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace
from fractions import Fraction
from statistics import median

from music21 import chord, expressions, key, layout, metadata, meter, note, pitch, stream, tempo

from omr_tools.build_score import _tied, _writable_segments, chords_for_hand, decompose, with_lyric
from omr_tools.full_score import clef_object, drum_events, lyric_by_start, percussion_factory, staff_notes
from omr_tools.glissandi import add_glissandi
from omr_tools.grid import QuantizedNote
from omr_tools.voices import split_voices
from zapada.score.harmony import Key, preferred_spelling
from zapada.score.percussion_notation import KIT_STAFF, PercussionStaff, percussion_staves
from zapada.score.rhythm_spelling import spell_note, spell_rest
from zapada.score.score_parts import ClefSpec
from zapada.score.score_plan import PlannedPart, abbreviate
from zapada.score.work_key import written_key
from zapada.transcription.track_notes import DRUM_KIT

RIGHT_CLEF = ClefSpec("G", 2)
LEFT_CLEF = ClefSpec("F", 4)
OTTAVA_PARTS = frozenset({"keyboard"})
HIGH_MEDIAN = 86  # D6: a bar of the treble staff whose notes sit around here goes under an 8va line
HIGH_FLOOR = 74
LOW_MEDIAN = 36  # C2: a bar of the bass staff whose notes sit around here goes under an 8vb line
LOW_CEILING = 48
OTTAVA = 12
CHORD_FAMILIES = ("keyboard", "plucked")
LETTER_ACCIDENTALS = {-2: "--", -1: "-", 0: "", 1: "#", 2: "##"}


@dataclass
class ExportInput:
    """A planned part with its notes quantized on the bar grid (sounding pitch, already fitted to the range)."""

    planned: PlannedPart
    notes: list[QuantizedNote]


@dataclass(frozen=True)
class StaffSpec:
    """What `musicxml_finish` needs of each `<part>` music21 writes, in order."""

    name: str
    abbreviation: str
    family: str
    planned: PlannedPart
    percussion: PercussionStaff | None = None
    staff_count: int = 1


@dataclass
class ScoreContent:
    """The texts and marks around the notes: chords (start in quarter notes, symbol), rehearsal marks (bar index,
    text) and the tempo marks (bar index, beats per minute)."""

    title: str
    chords: list[tuple[Fraction, str]] = field(default_factory=list)
    rehearsals: list[tuple[int, str]] = field(default_factory=list)
    tempos: list[tuple[int, int]] = field(default_factory=list)
    lane_names: dict[str, str] = field(default_factory=dict)


@dataclass
class BuiltScore:
    score: stream.Score
    staves: list[StaffSpec]
    ottavas: dict[int, list[tuple[int, int, int, str]]]  # <part> index: (staff, first bar, last bar, up or down)
    chords: dict[int, dict[int, list[tuple[Fraction, str]]]]  # <part> index: bar index: (offset, symbol)


def music21_key(work_key: Key) -> key.Key:
    accidental = LETTER_ACCIDENTALS[work_key.tonic_alter]
    tonic = work_key.tonic_letter + accidental
    return key.Key(tonic if work_key.mode == "major" else tonic.lower(), work_key.mode)


def spelled_pitch(midi_number: int, spelling_key: Key) -> pitch.Pitch:
    """A pitch named as the key asks (its scale notes by their own name, the rest by the key signature's side)."""
    letter, alter = preferred_spelling(midi_number % 12, spelling_key)
    octave = (midi_number - alter) // 12 - 1
    return pitch.Pitch(f"{letter}{LETTER_ACCIDENTALS[alter]}{octave}")


def time_signature(numerator: int) -> meter.TimeSignature:
    return meter.TimeSignature(f"{numerator}/4")


def _emit(measure: stream.Stream, start: Fraction, length: Fraction, factory: Callable, is_rest: bool,
          beats_per_bar: int, bar_length: Fraction, tie_in: bool = False, tie_out: bool = False) -> None:
    """Writes a note or rest over [start, start + length) of the bar, cut as the meter asks and tied."""
    end = start + length
    pieces = spell_rest(start, end, beats_per_bar, bar_length) if is_rest else spell_note(start, end, beats_per_bar)
    segments = [segment for piece_start, piece_end in pieces for segment in _writable_segments(piece_start, piece_end)]
    created = []
    for segment_start, segment_end in segments:
        position = segment_start
        for value in decompose(segment_end - segment_start):
            element = factory()
            element.duration = value
            measure.insert(position, element)
            created.append(element)
            position += Fraction(value.quarterLength).limit_denominator(48)
    if is_rest:
        if len(created) == 1 and start == 0 and end == bar_length:
            created[0].fullMeasure = True
        return
    _tied(created, tie_in, tie_out)


def _pieces_by_bar(events: list[tuple[Fraction, Fraction, list[int]]], bars: list[tuple[int, int]]) -> dict:
    by_bar: dict[int, list] = {}
    starts = [Fraction(start) for start, _ in bars]
    for start, length, pitches in events:
        end = start + length
        for index, (bar_start, bar_length) in enumerate(bars):
            piece_start = max(start, Fraction(bar_start))
            piece_end = min(end, Fraction(bar_start + bar_length))
            if piece_end > piece_start:
                by_bar.setdefault(index, []).append((piece_start - starts[index], piece_end - piece_start, pitches,
                                                     piece_start > start, piece_end < end))
            if bar_start >= end:
                break
    return by_bar


def build_staff(staff: stream.Stream, events: list[tuple[Fraction, Fraction, list[int]]],
                bars: list[tuple[int, int]], beats_per_bar: int, clef_spec: ClefSpec,
                make_factory: Callable[[list[int]], Callable], *, key_signature: int | None = None,
                lyrics: dict[Fraction, str] | None = None, bar_marks: Callable | None = None,
                held_events: list[tuple[Fraction, Fraction, list[int]]] | None = None) -> stream.Stream:
    """Fills `staff` (a Part or a PartStaff) with one measure per bar. A time signature goes on the first bar and only
    where the bar length changes; the first bar shorter than the meter is a pickup. `held_events` (`voices`) is a
    second voice: a bar with both writes 2 voices, the higher one with stems up and the rests of the lower one hidden
    (the upper voice carries the rhythm of the bar)."""
    by_bar = _pieces_by_bar(events, bars)
    held_by_bar = _pieces_by_bar(held_events or [], bars)
    previous_numerator = None
    for index, (bar_start, bar_length) in enumerate(bars):
        measure = stream.Measure(number=index if bars[0][1] < beats_per_bar else index + 1)
        is_pickup = index == 0 and bar_length < beats_per_bar
        numerator = beats_per_bar if is_pickup else bar_length
        if index == 0:
            measure.insert(0, clef_object(clef_spec))
            if key_signature is not None:
                measure.insert(0, key.KeySignature(key_signature))
        if numerator != previous_numerator:
            measure.insert(0, time_signature(numerator))
            previous_numerator = numerator
        if is_pickup:
            measure.paddingLeft = beats_per_bar - bar_length
        if bar_marks is not None:
            bar_marks(measure, index)
        bar_total = Fraction(bar_length)
        moving, held = by_bar.get(index, []), held_by_bar.get(index, [])
        if moving and held:
            upper, lower = (held, moving) if _mean_pitch(held) > _mean_pitch(moving) else (moving, held)
            for number, pieces in enumerate((upper, lower), 1):
                voice = stream.Voice(id=str(number))
                _fill(voice, pieces, Fraction(bar_start), bar_total, beats_per_bar, make_factory, lyrics)
                for element in voice.notes:
                    element.stemDirection = "up" if number == 1 else "down"
                if number == 2:
                    for rest in voice.getElementsByClass(note.Rest):
                        rest.style.hideObjectOnPrint = True
                measure.insert(0, voice)
        else:
            _fill(measure, moving or held, Fraction(bar_start), bar_total, beats_per_bar, make_factory, lyrics)
        staff.append(measure)
    staff.makeBeams(inPlace=True)
    return staff


def _mean_pitch(pieces: list) -> float:
    pitches = [pitch_number for piece in pieces for pitch_number in piece[2]]
    return sum(pitches) / len(pitches)


def _fill(container: stream.Stream, pieces: list, bar_start: Fraction, bar_total: Fraction, beats_per_bar: int,
          make_factory: Callable[[list[int]], Callable], lyrics: dict[Fraction, str] | None) -> None:
    """Writes the pieces of a bar (offset, length, pitches, tie in, tie out) into a measure or a voice, with rests
    between them."""
    cursor = Fraction(0)
    for offset, length, pitches, tie_in, tie_out in sorted(pieces, key=lambda piece: piece[0]):
        if offset < cursor:
            continue
        if offset > cursor:
            _emit(container, cursor, offset - cursor, note.Rest, True, beats_per_bar, bar_total)
        factory = make_factory(pitches)
        absolute = bar_start + offset
        if lyrics and not tie_in and absolute in lyrics:
            factory = with_lyric(factory, lyrics[absolute])
        _emit(container, offset, length, factory, False, beats_per_bar, bar_total, tie_in, tie_out)
        cursor = offset + length
    if cursor < bar_total:
        _emit(container, cursor, bar_total - cursor, note.Rest, True, beats_per_bar, bar_total)


def pitched_factory(spelling_key: Key) -> Callable[[list[int]], Callable]:
    def make(pitches: list[int]) -> Callable:
        spelled = [spelled_pitch(midi_number, spelling_key) for midi_number in pitches]
        if len(spelled) == 1:
            return lambda: note.Note(pitch.Pitch(spelled[0].nameWithOctave))
        return lambda: chord.Chord([pitch.Pitch(each.nameWithOctave) for each in spelled])

    return make


def ottava_bars(written: list[QuantizedNote], bars: list[tuple[int, int]], is_treble: bool) -> list[int]:
    """The bars of a keyboard staff whose notes sit so far above (treble) or below (bass) the staff that an 8va or 8vb
    line reads better than ledger lines."""
    chosen = []
    for index, (bar_start, bar_length) in enumerate(bars):
        pitches = [each.pitch for each in written if bar_start <= each.start < bar_start + bar_length]
        if not pitches:
            continue
        middle = median(pitches)
        is_high = is_treble and middle >= HIGH_MEDIAN and min(pitches) >= HIGH_FLOOR
        is_low = not is_treble and middle <= LOW_MEDIAN and max(pitches) <= LOW_CEILING
        if is_high or is_low:
            chosen.append(index)
    return chosen


def bar_runs(indices: list[int]) -> list[tuple[int, int]]:
    runs: list[tuple[int, int]] = []
    for index in indices:
        if runs and runs[-1][1] == index - 1:
            runs[-1] = (runs[-1][0], index)
        else:
            runs.append((index, index))
    return runs


def written_notes(entry: ExportInput) -> list[QuantizedNote]:
    """The notes at written pitch: a transposing instrument (clarinet, trumpet) reads them shifted."""
    shift = entry.planned.part.transposition
    return [replace(each, pitch=each.pitch - shift) for each in entry.notes]


def build_pitched(entry: ExportInput, bars: list[tuple[int, int]], beats_per_bar: int, work_key: Key,
                  bar_marks: Callable | None) -> tuple[list[stream.Stream], list[tuple[int, int, int, str]]]:
    """A pitched part: one staff, or a grand staff (two PartStaff under a brace) for a keyboard."""
    planned = entry.planned
    part_key = written_key(work_key, planned.part.transposition)
    factory = pitched_factory(part_key)
    written = written_notes(entry)
    marks = bar_marks
    ottavas: list[tuple[int, int, int, str]] = []
    if planned.is_grand_staff:
        staves = []
        for staff_number, (hand_notes, clef_spec) in enumerate(
                (([each for each in written if each.hand != "L"], RIGHT_CLEF),
                 ([each for each in written if each.hand == "L"], LEFT_CLEF)), 1):
            is_treble = clef_spec.sign == "G"
            for first, last in bar_runs(ottava_bars(hand_notes, bars, is_treble)):
                ottavas.append((staff_number, first, last, "down" if is_treble else "up"))
            staff = stream.PartStaff()
            staff.partName = planned.part.name
            held, moving = split_voices(hand_notes)
            staves.append(build_staff(staff, chords_for_hand(moving), bars, beats_per_bar, clef_spec, factory,
                                      key_signature=part_key.sharps, bar_marks=marks if staff_number == 1 else None,
                                      held_events=chords_for_hand(held)))
            add_glissandi(staff, hand_notes, Fraction(bars[0][0]))
        return staves, ottavas
    staff = stream.Part()
    staff.partName = planned.part.name
    lyrics = lyric_by_start(written) if planned.part.has_lyrics else None
    held, moving = ([], written) if lyrics is not None else split_voices(written)
    built = build_staff(staff, chords_for_hand(moving), bars, beats_per_bar, planned.part.clef, factory,
                        key_signature=part_key.sharps, lyrics=lyrics, bar_marks=marks,
                        held_events=chords_for_hand(held))
    add_glissandi(built, written, Fraction(bars[0][0]))
    return [built], ottavas


def build_percussion(entry: ExportInput, bars: list[tuple[int, int]], beats_per_bar: int,
                     bar_marks: Callable | None) -> tuple[list[stream.Part], list[PercussionStaff]]:
    """A percussion part: the drum set staff and a 1-line staff per other instrument."""
    is_drum_kit = entry.planned.part.instrument == DRUM_KIT
    staves = percussion_staves([each.pitch for each in entry.notes], is_drum_kit)
    built = []
    for number, staff_plan in enumerate(staves):
        notes = staff_notes(entry.notes, staff_plan)
        part = stream.Part()
        part.partName = staff_plan.name
        built.append(build_staff(part, drum_events(notes), bars, beats_per_bar, ClefSpec("percussion", 2),
                                 percussion_factory(staff_plan), bar_marks=bar_marks if number == 0 else None))
    return built, staves


def build_export_score(inputs: list[ExportInput], bars: list[tuple[int, int]], beats_per_bar: int, work_key: Key,
                       content: ScoreContent) -> BuiltScore:
    """The music21 score of the planned parts in order, with what `musicxml_finish` needs to complete it."""
    score = stream.Score()
    score.metadata = metadata.Metadata(title=content.title)
    staves: list[StaffSpec] = []
    ottavas: dict[int, list[tuple[int, int, int, str]]] = {}
    chords: dict[int, dict[int, list[tuple[Fraction, str]]]] = {}
    chord_owner = next((entry.planned.track for entry in inputs if entry.planned.part.family in CHORD_FAMILIES
                        and not entry.planned.part.transposition), None)
    if chord_owner is None:
        chord_owner = next((entry.planned.track for entry in inputs if not entry.planned.is_percussion
                            and not entry.planned.part.transposition), None)
    chords_by_bar = _chords_by_bar(content.chords, bars)
    is_first = True
    for entry in inputs:
        bar_marks = _score_marks(content) if is_first else None
        planned = entry.planned
        if planned.is_percussion:
            built, plans = build_percussion(entry, bars, beats_per_bar, bar_marks)
            if not built:
                continue
            for part, staff_plan in zip(built, plans, strict=True):
                name = (planned.part.name if staff_plan.id == KIT_STAFF
                        else content.lane_names.get(staff_plan.id, staff_plan.name))
                staves.append(StaffSpec(name, abbreviate(name), planned.part.family, planned, staff_plan))
                score.insert(0, part)
        else:
            built, part_ottavas = build_pitched(entry, bars, beats_per_bar, work_key, bar_marks)
            if entry.planned.track == chord_owner and chords_by_bar:
                chords[len(staves)] = chords_by_bar
            if part_ottavas:
                ottavas[len(staves)] = part_ottavas
            staves.append(StaffSpec(planned.part.name, planned.abbreviation, planned.part.family, planned,
                                    staff_count=len(built)))
            for staff in built:
                score.insert(0, staff)
            if len(built) > 1:
                score.insert(0, layout.StaffGroup(built, name=planned.part.name, symbol="brace"))
        is_first = False
    return BuiltScore(score, staves, ottavas, chords)


def _score_marks(content: ScoreContent) -> Callable:
    tempos = dict(content.tempos)
    rehearsals = dict(content.rehearsals)

    def mark(measure: stream.Measure, index: int) -> None:
        if index in rehearsals:
            measure.insert(0, expressions.RehearsalMark(rehearsals[index]))
        if index in tempos:
            measure.insert(0, tempo.MetronomeMark(number=tempos[index], referent=note.Note(type="quarter")))

    return mark


def _chords_by_bar(chords: list[tuple[Fraction, str]], bars: list[tuple[int, int]]) -> dict[int, list]:
    by_bar: dict[int, list] = {}
    index = 0
    for start, symbol in chords:
        while index + 1 < len(bars) and bars[index + 1][0] <= start:
            index += 1
        by_bar.setdefault(index, []).append((start - bars[index][0], symbol))
    return by_bar
