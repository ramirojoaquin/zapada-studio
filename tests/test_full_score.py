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
from zapada.score.score_parts import build_score_part

MEASURES = [(0, 4), (4, 4)]
BEATS = [index * 0.5 for index in range(9)]


def quantized(pitch: int, start: int, length: int = 1, hand: str | None = None, lyric: str | None = None):
    return QuantizedNote(pitch, Fraction(start), Fraction(start + length), 80, hand, lyric)


def part_input(identifier: str, track: str, notes: list, lyrics: bool = False) -> PartInput:
    instrument = load_catalog().get(identifier)
    return PartInput(build_score_part(track, f"track-{track}", instrument.name, instrument, has_lyrics=lyrics), notes)


def export(inputs: list[PartInput], tmp_path: Path, labels: DraftLabels = DraftLabels()):
    score, rows = build_full_score(inputs, MEASURES, BEATS, "Prueba", music21.key.Key("C"), labels)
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


def test_a_clarinet_is_written_a_tone_higher_with_a_transpose_element(tmp_path):
    root, _ = export([part_input("clarinet-bb", "clarinet", [quantized(60, 0)])], tmp_path)
    part = root.find("part")
    assert part.findtext("measure/attributes/transpose/chromatic") == "-2"
    assert part.findtext("measure/note/pitch/step") == "D"
    assert part.findtext("measure/attributes/key/fifths") == "2"


def test_drum_hits_sit_on_the_staff_positions_of_their_pieces(tmp_path):
    inputs = [part_input("drum-kit", "drums", [quantized(36, 0), quantized(38, 1), quantized(42, 2), quantized(46, 3)])]
    root, _ = export(inputs, tmp_path)
    notes = root.findall("part/measure/note")
    pitched = [(note.findtext("unpitched/display-step"), note.findtext("unpitched/display-octave"),
                note.findtext("notehead")) for note in notes if note.find("unpitched") is not None]
    assert pitched == [("F", "4", None), ("B", "4", None), ("A", "5", "x"), ("A", "5", "circle-x")]
    assert len(root.findall("part-list/score-part/score-instrument")) == 4


def test_simultaneous_drum_hits_become_one_chord(tmp_path):
    notes = [quantized(36, 0), quantized(42, 0)]
    assert drum_events(notes) == [(Fraction(0), Fraction(1), [36, 42])]


def test_drum_hits_never_cross_a_beat(tmp_path):
    [(start, length, _)] = drum_events([quantized(36, 0)])
    assert start + length == 1
    assert drum_events([QuantizedNote(36, Fraction(7, 2), Fraction(4), 80, None)])[0][1] == Fraction(1, 2)


def test_lyrics_go_on_the_notes_with_their_syllabic_state(tmp_path):
    notes = [quantized(60, 0, lyric="can-"), quantized(62, 1, lyric="-tar"), quantized(64, 2, lyric="hoy")]
    root, _ = export([part_input("tenor", "lead_vocals", notes, lyrics=True)], tmp_path)
    lyrics = [(lyric.findtext("syllabic"), lyric.findtext("text")) for lyric in root.iter("lyric")]
    assert lyrics == [("begin", "can"), ("end", "tar"), ("single", "hoy")]


def test_lyrics_stay_out_of_parts_that_are_not_the_voice(tmp_path):
    root, _ = export([part_input("guitar", "guitar", [quantized(55, 0, lyric="no")])], tmp_path)
    assert list(root.iter("lyric")) == []


def test_the_draft_writes_its_composer_line_and_hand_staves_in_the_given_language(tmp_path):
    piano = [part_input("piano", "piano", [quantized(72, 0, hand="R"), quantized(48, 0, hand="L")])]
    root, _ = export(piano, tmp_path)
    assert root.findtext("identification/creator") == "Automatic draft"
    assert [name.text for name in root.iter("part-name")] == ["Piano, right hand", "Piano, left hand"]
    spanish = DraftLabels("Borrador automático", "{part}, mano derecha", "{part}, mano izquierda")
    root, _ = export(piano, tmp_path, spanish)
    assert root.findtext("identification/creator") == "Borrador automático"
    assert [name.text for name in root.iter("part-name")] == ["Piano, mano derecha", "Piano, mano izquierda"]


def test_the_score_command_reads_the_draft_texts_after_the_work_folder():
    arguments, labels = parse_arguments(["obra", "--composer", "Borrador automático", "--right-hand", "{part}, md",
                                         "--left-hand", "{part}, mi", "midi"])
    assert (str(arguments.work_dir), arguments.source) == ("obra", "midi")
    assert labels == DraftLabels("Borrador automático", "{part}, md", "{part}, mi")
    assert parse_arguments(["obra"])[1] == DraftLabels()
