"""The full score in MusicXML: one part per instrument with its clef, its written pitch, its lyrics and its
percussion staff. Needs the engine environment (music21): skipped if it is not installed."""
import sys
import xml.etree.ElementTree as ElementTree
from fractions import Fraction
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
music21 = pytest.importorskip("music21")

from omr_tools.full_score import DraftLabels, PartInput, build_full_score, drum_events
from omr_tools.grid import QuantizedNote
from omr_tools.score_cli import parse_arguments

from zapada.instruments.catalog import load_catalog
from zapada.score.percussion_notation import NORMAL_NOTEHEAD, percussion_staves, stroke_for
from zapada.score.score_parts import build_score_part

MEASURES = [(0, 4), (4, 4)]
BEATS = [index * 0.5 for index in range(9)]


def quantized(pitch: int, start: int, length: int = 1, hand: str | None = None, lyric: str | None = None):
    return QuantizedNote(pitch, Fraction(start), Fraction(start + length), 80, hand, lyric)


def part_input(identifier: str, track: str, notes: list, lyrics: bool = False) -> PartInput:
    instrument = load_catalog().get(identifier)
    return PartInput(build_score_part(track, f"track-{track}", instrument.name, instrument, has_lyrics=lyrics), notes)


def export(inputs: list[PartInput], tmp_path: Path, labels: DraftLabels = DraftLabels()):
    score, rows = build_full_score(inputs, MEASURES, BEATS, "Test", music21.key.Key("C"), labels)
    target = tmp_path / "score.musicxml"
    score.write("musicxml", fp=str(target))
    return ElementTree.parse(target).getroot(), rows


def clefs_of(part) -> list[tuple[str, str | None]]:
    clef = part.find("measure/attributes/clef")
    return clef.findtext("sign"), clef.findtext("clef-octave-change")


def test_each_instrument_is_a_part_in_the_given_order_with_its_clef(tmp_path):
    inputs = [part_input("drum-kit", "drums", [quantized(36, 0), quantized(42, 1)]),
              part_input("piano", "piano", [quantized(72, 0, hand="R"), quantized(48, 0, hand="L")]),
              part_input("guitar", "guitar", [quantized(55, 0)]),
              part_input("bass-4-string", "bass", [quantized(40, 0)])]
    root, rows = export(inputs, tmp_path)
    parts = root.findall("part")
    assert [clefs_of(part) for part in parts] == [("percussion", None), ("G", None), ("F", None), ("G", "-1"),
                                                  ("F", "-1")]
    assert [(row["track"], row["parts"]) for row in rows] == [("drums", [0]), ("piano", [1, 2]), ("guitar", [3]),
                                                              ("bass", [4])]
    assert [row["staff"] for row in rows] == ["percussion", "grand", "single", "single"]
    assert rows[0]["lanes"] == ["drum-set"] and all("lanes" not in row for row in rows[1:])


def test_a_clarinet_is_written_a_tone_higher_with_a_transpose_element(tmp_path):
    root, _ = export([part_input("clarinet-bb", "clarinet", [quantized(60, 0)])], tmp_path)
    part = root.find("part")
    assert part.findtext("measure/attributes/transpose/chromatic") == "-2"
    assert part.findtext("measure/note/pitch/step") == "D"
    assert part.findtext("measure/attributes/key/fifths") == "2"


def test_drum_hits_sit_where_the_export_writes_them(tmp_path):
    """The draft and the export share `percussion_notation`: the same line, space and notehead for every sound."""
    sounds = (36, 38, 42, 46)
    inputs = [part_input("drum-kit", "drums", [quantized(sound, beat) for beat, sound in enumerate(sounds)])]
    root, _ = export(inputs, tmp_path)
    notes = root.findall("part/measure/note")
    pitched = [(note.findtext("unpitched/display-step"), note.findtext("unpitched/display-octave"),
                note.findtext("notehead") or NORMAL_NOTEHEAD) for note in notes if note.find("unpitched") is not None]
    strokes = [stroke_for(sound, is_drum_kit=True) for sound in sounds]
    assert pitched == [(stroke.display_step, str(stroke.display_octave), stroke.notehead) for stroke in strokes]


def test_latin_percussion_gets_a_one_line_staff_per_instrument_in_the_draft(tmp_path):
    notes = [quantized(108, 0), quantized(110, 1), quantized(38, 2)]
    root, rows = export([part_input("percussion", "drums", notes)], tmp_path)
    parts = root.findall("part")
    assert rows[0]["parts"] == [0, 1, 2]
    # parts.json says which instrument each staff holds, so the viewer names them.
    assert rows[0]["lanes"] == [staff.id for staff in percussion_staves([note.pitch for note in notes])]
    assert [part.findtext("measure/attributes/staff-details/staff-lines") for part in parts] == ["1", "1", "1"]
    assert all(len([note for note in part.iter("note") if note.find("unpitched") is not None]) == 1 for part in parts)


def test_simultaneous_drum_hits_become_one_chord(tmp_path):
    notes = [quantized(36, 0), quantized(42, 0)]
    assert drum_events(notes) == [(Fraction(0), Fraction(1), [36, 42])]


def test_drum_hits_never_cross_a_beat(tmp_path):
    [(start, length, _)] = drum_events([quantized(36, 0)])
    assert start + length == 1
    assert drum_events([QuantizedNote(36, Fraction(7, 2), Fraction(4), 80, None)])[0][1] == Fraction(1, 2)


def test_lyrics_go_on_the_notes_with_their_syllabic_state(tmp_path):
    notes = [quantized(60, 0, lyric="can-"), quantized(62, 1, lyric="-tar"), quantized(64, 2, lyric="today")]
    root, _ = export([part_input("tenor", "lead_vocals", notes, lyrics=True)], tmp_path)
    lyrics = [(lyric.findtext("syllabic"), lyric.findtext("text")) for lyric in root.iter("lyric")]
    assert lyrics == [("begin", "can"), ("end", "tar"), ("single", "today")]


def test_lyrics_stay_out_of_parts_that_are_not_the_voice(tmp_path):
    root, _ = export([part_input("guitar", "guitar", [quantized(55, 0, lyric="no")])], tmp_path)
    assert list(root.iter("lyric")) == []


def test_the_draft_writes_its_composer_line_and_hand_staves_in_the_given_language(tmp_path):
    piano = [part_input("piano", "piano", [quantized(72, 0, hand="R"), quantized(48, 0, hand="L")])]
    root, _ = export(piano, tmp_path)
    assert root.findtext("identification/creator") == "Automatic draft"
    assert [name.text for name in root.iter("part-name")] == ["Piano, right hand", "Piano, left hand"]
    labels = DraftLabels("Machine draft", "{part}, R", "{part}, L")
    root, _ = export(piano, tmp_path, labels)
    assert root.findtext("identification/creator") == "Machine draft"
    assert [name.text for name in root.iter("part-name")] == ["Piano, R", "Piano, L"]


def test_the_score_command_reads_the_draft_texts_after_the_work_folder():
    arguments, labels = parse_arguments(["work", "--composer", "Machine draft", "--right-hand", "{part}, R",
                                         "--left-hand", "{part}, L", "midi"])
    assert (str(arguments.work_dir), arguments.source) == ("work", "midi")
    assert labels == DraftLabels("Machine draft", "{part}, R", "{part}, L")
    assert parse_arguments(["work"])[1] == DraftLabels()


def glissandi_of(part) -> list[tuple[str, str, str]]:
    """(type, line type, written note) of each glissando mark of a part, in order."""
    def name(note) -> str:
        sharps = "#" * int(note.findtext("pitch/alter") or 0)
        return note.findtext("pitch/step") + sharps + note.findtext("pitch/octave")

    return [(mark.get("type"), mark.get("line-type"), name(note))
            for note in part.iter("note") for mark in note.findall("notations/glissando")]


def test_a_glide_is_a_glissando_line_from_the_note_it_leaves_to_the_one_it_reaches(tmp_path):
    # B4 held over 2 beats (tied across the bar) glides up to E5; a clarinet in B flat writes both a tone above.
    violin = [QuantizedNote(71, Fraction(2), Fraction(5), 80, None, None, 5), quantized(76, 5, 2), quantized(74, 7)]
    clarinet = [QuantizedNote(71, Fraction(0), Fraction(2), 80, None, None, 5), quantized(76, 2, 2)]
    root, _rows = export([part_input("violin", "violin", violin), part_input("clarinet-bb", "clarinet", clarinet)],
                         tmp_path)
    violin_part, clarinet_part = root.findall("part")
    assert glissandi_of(violin_part) == [("start", "solid", "B4"), ("stop", "solid", "E5")]
    assert glissandi_of(clarinet_part) == [("start", "solid", "C#5"), ("stop", "solid", "F#5")]


def test_a_glide_without_its_arrival_note_writes_no_glissando(tmp_path):
    root, _rows = export([part_input("violin", "violin", [QuantizedNote(71, Fraction(0), Fraction(2), 80, None,
                                                                         None, 5), quantized(74, 2)])], tmp_path)
    assert glissandi_of(root.find("part")) == []
