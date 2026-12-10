"""Constructor de notas con Verovio: ligaduras, acordes, tresillos, repeticiones, dos pentagramas, pedal y tempo."""
import json
import sys
from pathlib import Path

import mido
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))

pytest.importorskip("verovio")

from omr_tools.paths import resolve_omr_outputs
from omr_tools.pdf2midi import write_midi_and_notes
from omr_tools.score_notes import read_score, strip_repeat_suffix

from zapada.errors import CodedError

ATTRIBUTES = ('<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time>'
              '<staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef>'
              '<clef number="2"><sign>F</sign><line>4</line></clef></attributes>')


def pitch(step: str, octave: int) -> str:
    return f"<pitch><step>{step}</step><octave>{octave}</octave></pitch>"


def note(step: str, octave: int, divisions: int, note_type: str, *, staff: int = 1, chord: bool = False,
         tie: str | None = None, extra: str = "") -> str:
    ties = f'<tie type="{tie}"/>' if tie else ""
    tied = f'<notations><tied type="{tie}"/></notations>' if tie else ""
    return (f"<note>{'<chord/>' if chord else ''}{pitch(step, octave)}<duration>{divisions}</duration>{ties}"
            f"<voice>{staff}</voice><type>{note_type}</type>{extra}<staff>{staff}</staff>{tied}</note>")


def rest(divisions: int, staff: int) -> str:
    return f"<note><rest/><duration>{divisions}</duration><voice>{staff}</voice><staff>{staff}</staff></note>"


def write_score(folder: Path, measures: list[str], first_attributes: str = ATTRIBUTES,
                name: str = "score.musicxml") -> Path:
    body = "".join(f'<measure number="{index}">{first_attributes if index == 1 else ""}{content}</measure>'
                   for index, content in enumerate(measures, start=1))
    path = folder / name
    path.write_text('<?xml version="1.0"?><score-partwise version="4.0"><part-list><score-part id="P1">'
                    f'<part-name>P</part-name></score-part></part-list><part id="P1">{body}</part></score-partwise>',
                    encoding="utf-8")
    return path


def spans(reading) -> list[tuple[int, float, float, str | None]]:
    return [(n.pitch, n.start, n.end, n.hand) for n in reading.notes]


def test_a_tied_note_is_one_sounding_note_with_the_id_of_the_first(tmp_path):
    first = note("C", 5, 8, "whole", tie="start")
    second = note("C", 5, 4, "half", tie="stop")
    reading = read_score(write_score(tmp_path, [first, second],
                                     first_attributes=ATTRIBUTES.replace("<staves>2</staves>", "")))
    assert len(reading.notes) == 1
    assert (reading.notes[0].start, reading.notes[0].end) == (0.0, 6.0)


def test_a_chord_gives_one_note_per_member_with_its_own_id(tmp_path):
    reading = read_score(write_score(tmp_path, [note("C", 4, 8, "whole") + note("E", 4, 8, "whole", chord=True)
                                                + note("G", 4, 8, "whole", chord=True)]))
    assert sorted(n.pitch for n in reading.notes) == [60, 64, 67]
    assert len({n.score_id for n in reading.notes}) == 3


def test_a_triplet_keeps_its_fractional_quarters(tmp_path):
    triplet = "<time-modification><actual-notes>3</actual-notes><normal-notes>2</normal-notes></time-modification>"
    bracket = lambda kind: f'<notations><tuplet type="{kind}"/></notations>'
    triplet_notes = [note(step, 4, 1, "eighth", extra=triplet) for step in "CDE"]
    triplet_notes[0] = triplet_notes[0].replace("</note>", bracket("start") + "</note>")
    triplet_notes[2] = triplet_notes[2].replace("</note>", bracket("stop") + "</note>")
    measure = ("".join(triplet_notes)
               + note("F", 4, 6, "half") + note("G", 4, 3, "quarter"))
    attributes = ATTRIBUTES.replace("<divisions>2</divisions>",
                                    "<divisions>3</divisions>").replace("<staves>2</staves>", "")
    starts = [n.start for n in read_score(write_score(tmp_path, [measure], first_attributes=attributes)).notes]
    assert starts == pytest.approx([0.0, 1 / 3, 2 / 3, 1.0, 3.0])


def test_repeats_are_expanded_with_the_ids_of_the_second_pass_marked(tmp_path):
    first = ('<barline location="left"><repeat direction="forward"/></barline>' + note("C", 5, 8, "whole"))
    second = note("D", 5, 8, "whole") + '<barline location="right"><repeat direction="backward"/></barline>'
    reading = read_score(write_score(tmp_path, [first, second]))
    assert [(n.pitch, n.start) for n in reading.notes] == [(72, 0.0), (74, 4.0), (72, 8.0), (74, 12.0)]
    assert reading.measures == 2
    assert reading.notes[2].score_id != reading.notes[0].score_id
    assert strip_repeat_suffix(reading.notes[2].score_id) == reading.notes[0].score_id


def test_staff_one_is_the_right_hand_and_staff_two_the_left(tmp_path):
    measure = (note("C", 5, 8, "whole") + "<backup><duration>8</duration></backup>" + note("C", 3, 8, "whole", staff=2))
    assert spans(read_score(write_score(tmp_path, [measure]))) == [(48, 0.0, 4.0, "L"), (72, 0.0, 4.0, "R")]


def test_a_single_staff_leaves_the_hand_unassigned(tmp_path):
    reading = read_score(write_score(tmp_path, [note("C", 5, 8, "whole")],
                                     first_attributes=ATTRIBUTES.replace("<staves>2</staves>", "")))
    assert [n.hand for n in reading.notes] == [None] and reading.staves == 1


def test_the_pedal_marks_become_spans_in_quarters(tmp_path):
    pedal = lambda kind: f'<direction><direction-type><pedal type="{kind}" line="yes"/></direction-type></direction>'
    measures = [pedal("start") + note("C", 5, 8, "whole"),
                note("D", 5, 4, "half") + pedal("change") + note("E", 5, 4, "half"),
                note("F", 5, 8, "whole") + pedal("stop")]
    reading = read_score(write_score(tmp_path, measures))
    first, second = [(round(span.start, 1), round(span.end, 1)) for span in reading.pedal]
    assert first == (0.0, 6.0) and second[0] == 6.0 and 11.0 < second[1] <= 12.0


def test_a_file_that_is_not_a_score_is_a_coded_error(tmp_path):
    broken = tmp_path / "broken.musicxml"
    broken.write_text("not xml", encoding="utf-8")
    with pytest.raises(CodedError) as error:
        read_score(broken)
    assert error.value.info.code == "score-unreadable"


def test_notes_json_and_midi_scale_the_quarters_with_the_tempo(tmp_path):
    left = lambda step: "<backup><duration>8</duration></backup>" + note(step, 3, 8, "whole", staff=2)
    path = write_score(tmp_path, [note("C", 5, 8, "whole") + left("C"), note("D", 5, 8, "whole") + left("D")])
    outputs = resolve_omr_outputs(tmp_path / "out")
    write_midi_and_notes(path, outputs, "omr", tempo_override=60)
    payload = json.loads(outputs.notes.read_text(encoding="utf-8"))
    assert [(n["pitch"], n["start"], n["end"], n["hand"]) for n in payload["notes"] if n["hand"] == "R"] == [
        (72, 0.0, 4.0, "R"), (74, 4.0, 8.0, "R")]
    assert all(n["score_id"] for n in payload["notes"]) and payload["version"] == 1

    summary = write_midi_and_notes(path, outputs, "omr", tempo_override=120)
    payload = json.loads(outputs.notes.read_text(encoding="utf-8"))
    assert summary["tempo"].source == "manual" and [(n["start"], n["end"]) for n in payload["notes"] if n["pitch"]
                                                    == 74] == [(2.0, 4.0)]
    midi = mido.MidiFile(str(outputs.midi))
    tempos = [message.tempo for track in midi.tracks for message in track if message.type == "set_tempo"]
    ticks = [(message.type, message.time) for message in midi.tracks[1] if message.type.startswith("note")]
    ticks = [tick for tick in ticks if tick[0] == "note_on" or tick[1]]
    assert tempos == [500000] and midi.ticks_per_beat == 480
    assert ("note_off", 1920) in ticks


def test_a_score_without_notes_is_an_error(tmp_path):
    path = write_score(tmp_path, [rest(8, 1)])
    with pytest.raises(CodedError) as error:
        write_midi_and_notes(path, resolve_omr_outputs(tmp_path / "out"), "omr")
    assert error.value.info.code == "score-no-notes"


# negra=60, negra=120, "Presto" (184), sin marca
TEMPO_CHANGES = Path(__file__).parent / "fixtures" / "tempo-changes.musicxml"


def seconds_by_pitch(payload: dict) -> dict[int, tuple[float, float]]:
    return {note["pitch"]: (note["start"], note["end"]) for note in payload["notes"]}


def test_the_tempo_changes_of_the_score_move_the_seconds_and_the_midi(tmp_path):
    outputs = resolve_omr_outputs(tmp_path)
    summary = write_midi_and_notes(TEMPO_CHANGES, outputs, "notation")
    spans = seconds_by_pitch(json.loads(outputs.notes.read_text(encoding="utf-8")))
    fourth = 6.0 + 4 * 60 / 184
    assert [spans[pitch][0] for pitch in (60, 62, 64, 65)] == pytest.approx([0.0, 4.0, 6.0, fourth], abs=1e-3)
    assert spans[65][1] == pytest.approx(fourth + 4 * 60 / 184, abs=1e-3)
    assert summary["tempo"].bpm == 60 and summary["tempo"].source == "metronome"
    midi = mido.MidiFile(str(outputs.midi))
    changes = [(message.time, message.tempo) for message in midi.tracks[0] if message.type == "set_tempo"]
    assert changes == [(0, 1_000_000), (4 * 480, 500_000), (4 * 480, round(60_000_000 / 184))]
    assert sum(message.time for message in midi.tracks[1] if message.type != "end_of_track") == 16 * 480


def test_a_manual_tempo_scales_the_whole_map_by_new_over_first(tmp_path):
    outputs = resolve_omr_outputs(tmp_path)
    summary = write_midi_and_notes(TEMPO_CHANGES, outputs, "notation", tempo_override=120)
    spans = seconds_by_pitch(json.loads(outputs.notes.read_text(encoding="utf-8")))
    assert [spans[pitch][0] for pitch in (60, 62, 64)] == pytest.approx([0.0, 2.0, 3.0])
    assert spans[65][0] == pytest.approx((6.0 + 4 * 60 / 184) / 2, abs=1e-3)
    assert summary["tempo"].bpm == 120 and summary["tempo"].source == "manual"
    midi = mido.MidiFile(str(outputs.midi))
    assert [message.tempo for message in midi.tracks[0] if message.type == "set_tempo"] == [
        500_000, 250_000, round(60_000_000 / 368)]
