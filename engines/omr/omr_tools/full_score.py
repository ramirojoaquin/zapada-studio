"""The score of all the instruments of a work: one part per transcribed track, with its clef, its written pitch, its
lyrics (the lead voice) or its percussion staff (the drums). The parts come from `zapada.score.score_parts`."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from fractions import Fraction

from music21 import clef, instrument, interval, key, layout, metadata, note, percussion, stream, tempo

from omr_tools.build_score import build_part, tempo_marks
from omr_tools.glissandi import add_glissandi
from omr_tools.grid import QuantizedNote, notatable_length
from omr_tools.lyric_notes import joined_syllables
from zapada.score.percussion_notation import NORMAL_NOTEHEAD, PercussionStaff, percussion_staves
from zapada.score.score_parts import STAFF_GRAND, STAFF_PERCUSSION, ClefSpec, ScorePart
from zapada.transcription.track_notes import DRUM_KIT

FIVE_LINES = 5
RIGHT_CLEF = ClefSpec("G", 2)
LEFT_CLEF = ClefSpec("F", 4)


@dataclass(frozen=True)
class DraftLabels:
    """The texts the draft writes, in the app's language (the app passes them; English when run by hand): the composer
    line and the staff name of each hand of a keyboard, where `{part}` is the part's name."""

    composer: str = "Automatic draft"
    right_hand: str = "{part}, right hand"
    left_hand: str = "{part}, left hand"


@dataclass
class PartInput:
    """A part with its already quantized notes (with the hand on those of a keyboard)."""

    part: ScorePart
    notes: list[QuantizedNote]


def lyric_by_start(notes: list[QuantizedNote]) -> dict[Fraction, str]:
    """The syllable of each written onset; 2 syllables whose notes snap to the same onset share it (`joined_syllables`)
    so none is lost."""
    result: dict[Fraction, str] = {}
    for quantized in notes:
        if quantized.lyric:
            known = result.get(quantized.start)
            result[quantized.start] = quantized.lyric if known is None else joined_syllables(known, quantized.lyric)
    return result


def clef_object(spec: ClefSpec) -> clef.Clef:
    if spec.sign == "percussion":
        return clef.PercussionClef()
    made = clef.clefFromString(f"{spec.sign}{spec.line}")
    made.octaveChange = spec.octave_change
    return made


def drum_events(notes: list[QuantizedNote]) -> list[tuple[Fraction, Fraction, list[int]]]:
    """Drum hits per onset: each lasts until the next one or until the end of its beat (without crossing the
    barline), so there are no ties."""
    by_start: dict[Fraction, set[int]] = {}
    for quantized in notes:
        by_start.setdefault(quantized.start, set()).add(quantized.pitch)
    starts = sorted(by_start)
    events = []
    for index, start in enumerate(starts):
        next_start = starts[index + 1] if index + 1 < len(starts) else None
        beat_end = Fraction(int(start) + 1)
        end = min(beat_end, next_start) if next_start is not None else beat_end
        events.append((start, notatable_length(start, end, next_start), sorted(by_start[start])))
    return events


def percussion_factory(staff: PercussionStaff) -> Callable[[list[int]], Callable]:
    """What is written for the hits of one onset on a percussion staff: each sound on its line or space and with its
    notehead (`zapada.score.percussion_notation`); 2 sounds on the same place and notehead are written once."""
    strokes = {stroke.note: stroke for stroke in staff.strokes}

    def element(note_number: int) -> note.Unpitched:
        stroke = strokes[note_number]
        made = note.Unpitched()
        made.displayStep = stroke.display_step
        made.displayOctave = stroke.display_octave
        if stroke.notehead != NORMAL_NOTEHEAD:
            made.notehead = stroke.notehead
        return made

    def make(notes: list[int]) -> Callable:
        positions: dict[tuple[int, str], int] = {}
        for note_number in notes:
            stroke = strokes[note_number]
            positions.setdefault((stroke.position, stroke.notehead), note_number)
        chosen = list(positions.values())

        def build():
            elements = [element(note_number) for note_number in chosen]
            return elements[0] if len(elements) == 1 else percussion.PercussionChord(elements)

        return build

    return make


def staff_notes(notes: list[QuantizedNote], staff: PercussionStaff) -> list[QuantizedNote]:
    """The hits of a part that go on one of its percussion staves."""
    sounds = {stroke.note for stroke in staff.strokes}
    return [quantized for quantized in notes if quantized.pitch in sounds]


def transposing_instrument(part: ScorePart) -> instrument.Instrument:
    made = instrument.Instrument()
    made.instrumentName = part.name
    made.transposition = interval.Interval(part.transposition)
    return made


def build_pitched_part(part: ScorePart, notes: list[QuantizedNote], measures: list[tuple[int, int]],
                       tonality: key.Key, clef_spec: ClefSpec, name: str) -> stream.Part:
    """A pitched part. If the instrument sheet asks for another key (clarinet, saxophones), the notes and the key
    signature are written in that key and the MusicXML carries `<transpose>`; otherwise the notes stay at their real
    pitch."""
    shift = part.transposition
    written_key = tonality.transpose(-shift) if shift else tonality
    written = [replace(q, pitch=q.pitch - shift) for q in notes]
    built = build_part(written, measures, written_key, clef_object(clef_spec), name,
                       lyrics=lyric_by_start(written) if part.has_lyrics else None,
                       instruments=[transposing_instrument(part)] if shift else None)
    add_glissandi(built, written, Fraction(measures[0][0]) if measures else Fraction(0))
    if shift:
        built.atSoundingPitch = False
    return built


def build_percussion_parts(part: ScorePart, notes: list[QuantizedNote], measures: list[tuple[int, int]],
                           tonality: key.Key, staves: list[PercussionStaff]) -> list[stream.Part]:
    """The staves of a percussion part as the export writes them (`percussion_staves`): the drum set staff of a drum
    kit and a 1-line staff per other instrument, so Latin percussion is drawn too."""
    built = []
    for staff in staves:
        hits = staff_notes(notes, staff)
        made = build_part(hits, measures, tonality, clef_object(part.clef), staff.name, events=drum_events(hits),
                          make_factory=percussion_factory(staff), with_key=False)
        if staff.lines != FIVE_LINES:
            made.getElementsByClass(stream.Measure)[0].insert(0, layout.StaffLayout(staffLines=staff.lines))
        built.append(made)
    return built


def part_percussion_staves(entry: PartInput) -> list[PercussionStaff]:
    """The staves of a percussion part (none for a pitched one)."""
    if entry.part.staff != STAFF_PERCUSSION:
        return []
    return percussion_staves([quantized.pitch for quantized in entry.notes], entry.part.instrument == DRUM_KIT)


def build_part_staves(entry: PartInput, measures: list[tuple[int, int]], tonality: key.Key,
                      labels: DraftLabels) -> list[stream.Part]:
    part = entry.part
    if part.staff == STAFF_PERCUSSION:
        return build_percussion_parts(part, entry.notes, measures, tonality, part_percussion_staves(entry))
    if part.staff == STAFF_GRAND:
        right = [quantized for quantized in entry.notes if quantized.hand != "L"]
        left = [quantized for quantized in entry.notes if quantized.hand == "L"]
        right_name = labels.right_hand.replace("{part}", part.name)
        left_name = labels.left_hand.replace("{part}", part.name)
        return [build_pitched_part(part, right, measures, tonality, RIGHT_CLEF, right_name),
                build_pitched_part(part, left, measures, tonality, LEFT_CLEF, left_name)]
    return [build_pitched_part(part, entry.notes, measures, tonality, part.clef, part.name)]


def clef_label(spec: ClefSpec) -> str:
    return spec.sign + (f"{spec.octave_change:+d}" if spec.octave_change else "")


def build_full_score(inputs: list[PartInput], measures: list[tuple[int, int]], beats: list[float], title: str,
                     tonality: key.Key, labels: DraftLabels = DraftLabels()) -> tuple[stream.Score, list[dict]]:
    """The score with all the parts in order. Also returns, per part, which `<part>` of the MusicXML are its own
    (a keyboard has 2, one per hand) so the viewer can show just one, and for a percussion part the instrument of each
    of them (`lanes`: the drum set staff or a lane of the percussion viewer), so the viewer names them."""
    score = stream.Score()
    score.metadata = metadata.Metadata(title=title, composer=labels.composer)
    built_parts: list[stream.Part] = []
    rows: list[dict] = []
    for entry in inputs:
        staves = build_part_staves(entry, measures, tonality, labels)
        if entry.part.staff == STAFF_GRAND:
            score.insert(0, layout.StaffGroup(staves, name=entry.part.name, symbol="brace"))
        rows.append({"track": entry.part.track, "name": entry.part.name, "instrument": entry.part.instrument,
                     "family": entry.part.family, "staff": entry.part.staff, "clef": clef_label(entry.part.clef),
                     "transposition": entry.part.transposition,
                     "parts": list(range(len(built_parts), len(built_parts) + len(staves)))})
        lanes = [staff.id for staff in part_percussion_staves(entry)]
        if lanes:
            rows[-1]["lanes"] = lanes
        built_parts.extend(staves)
    for number, bpm in tempo_marks(beats, measures):
        built_parts[0].getElementsByClass(stream.Measure)[number].insert(0, tempo.MetronomeMark(number=bpm))
    for built in built_parts:
        score.insert(0, built)
    return score, rows
