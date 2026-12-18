"""The score engine of export-score on a synthetic band: the full score and a part score as MusicXML 3.0 that
validates against the W3C schema (with lxml, where it is installed), with its instruments and General MIDI sounds, the
percussion on drum set and 1-line staves whose notes point to their instrument, a transposing part written with
`<transpose>`, the piano on a grand staff, one meter and the page of the paper asked for. Needs the engine environment
(music21): skipped without it."""
from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as ElementTree
import zipfile
from pathlib import Path

import mido
import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "engines" / "omr"))
pytest.importorskip("music21")

from omr_tools import export_cli
from omr_tools.musicxml_finish import engraving_copy
from test_parts import BAND, make_work

from zapada.chords.document import ChordsDocument, ChordSegment, write_chords_file
from zapada.progress import ProgressReporter
from zapada.score.musicxml_compat import ELEMENTS_3_0, NEWER_ATTRIBUTES
from zapada.transcription.notes_io import write_notes_file
from zapada.transcription.track_notes import record_track
from zapada.works.score_export import (
    CONTAINER_FOLDER,
    FORMAT_MIDI,
    FORMAT_MUSICXML,
    FORMAT_MXL,
    PAPER_LETTER,
    ScoreExportRequest,
)
from zapada.works.work import WorkPaths

SCHEMA_FILE = Path(__file__).parent / "data" / "musicxml" / "musicxml.xsd"
BEAT = 0.5
BEATS = [index * BEAT for index in range(66)]


def note(pitch: int, beat: float, length: float = 1.0, hand: str | None = None) -> dict:
    entry = {"pitch": pitch, "start": beat * BEAT, "end": (beat + length) * BEAT, "velocity": 80}
    if hand:
        entry["hand"] = hand
    return entry


def write_track(paths: WorkPaths, track: str, instrument: str, notes: list[dict]) -> None:
    write_notes_file(paths.notes_file(f"track-{track}"), f"track-{track}", notes, [])
    record_track(paths, track, {"instrument": instrument})


@pytest.fixture
def band(tmp_path) -> WorkPaths:
    """A band of 16 bars in 4/4 at 120: drums with Latin percussion, piano, guitar, voice and bass."""
    paths = make_work(tmp_path / "band", BAND)
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    paths.work_file.write_text(json.dumps({"title": "Band", "duration": 33.0}), encoding="utf-8")
    paths.beats_file.parent.mkdir(parents=True, exist_ok=True)
    paths.beats_file.write_text(json.dumps({"version": 1, "source": "test", "beats": BEATS,
                                            "downbeats": BEATS[::4]}), encoding="utf-8")
    drums = [note(36, beat) for beat in range(0, 64, 2)] + [note(38, beat) for beat in range(1, 64, 2)]
    drums += [note(108, beat + 0.5, 0.5) for beat in range(0, 64)] + [note(110, beat) for beat in range(0, 64, 4)]
    write_track(paths, "drums", "percussion", drums)
    piano = [note(72 + beat % 5, beat, hand="R") for beat in range(64)] + [
        note(48, beat, 4, hand="L") for beat in range(0, 64, 4)]
    write_notes_file(paths.notes_file("piano-stem"), "piano-stem", piano, [])
    write_track(paths, "guitar", "guitar", [note(64, beat, 2) for beat in range(0, 32, 2)])
    write_track(paths, "lead_vocals", "tenor", [note(67, beat, 2) for beat in range(16, 48, 2)])
    write_track(paths, "bass", "bass-4-string", [note(40, beat, 1) for beat in range(0, 64)])
    return paths


class Schema:
    """The MusicXML 4.0 schema, checked with lxml (a development dependency)."""

    def __init__(self) -> None:
        self.schema = etree.XMLSchema(etree.parse(str(SCHEMA_FILE)))

    def assert_valid(self, path: Path) -> None:
        assert self.schema.validate(etree.parse(str(path))), self.schema.error_log


@pytest.fixture(scope="module")
def schema() -> Schema:
    return Schema()


def export(paths: WorkPaths, out: Path, **options) -> list[Path]:
    request = ScoreExportRequest(paths.root, out, "Band", (FORMAT_MUSICXML,), **options)
    return export_cli.export_transcribed_score(request, ProgressReporter())


def test_the_export_declares_musicxml_3_0_and_holds_nothing_newer(band, tmp_path):
    written, = export(band, tmp_path / "out")
    text = written.read_text(encoding="utf-8")
    assert "MusicXML 3.0 Partwise//EN" in text and "4.0" not in text
    root = ElementTree.parse(written).getroot()
    assert root.get("version") == "3.0"
    assert {element.tag for element in root.iter()} <= ELEMENTS_3_0
    assert not [(element.tag, name) for element in root.iter() for name in element.attrib
                if name in NEWER_ATTRIBUTES.get(element.tag, ())]


def test_the_mxl_and_the_midi_are_made_from_that_same_score(band, tmp_path):
    out = tmp_path / "out"
    request = ScoreExportRequest(band.root, out, "Band", (FORMAT_MUSICXML, FORMAT_MXL, FORMAT_MIDI))
    written = export_cli.export_transcribed_score(request, ProgressReporter())
    assert sorted(path.name for path in written) == ["Band.mid", "Band.musicxml", "Band.mxl"]
    with zipfile.ZipFile(out / "Band.mxl") as archive:
        assert archive.read("Band.musicxml") == (out / "Band.musicxml").read_bytes()
    root = ElementTree.parse(out / "Band.musicxml").getroot()
    midi = mido.MidiFile(out / "Band.mid")
    assert len(midi.tracks) == len(root.findall("part")) + 1
    assert any(message.type == "note_on" for track in midi.tracks for message in track)


def test_the_full_score_is_valid_in_orchestral_order(band, tmp_path, schema):
    written, = export(band, tmp_path / "out", paper=PAPER_LETTER, part_names={"bass": "Bajo"})
    schema.assert_valid(written)
    root = ElementTree.parse(written).getroot()
    names = [entry.findtext("part-name") for entry in root.iter("score-part")]
    assert names[0] == "Shakers or tambourine" and names[-1] == "Bajo"
    assert names.index("Piano") < names.index("Guitar") < names.index("Lead vocals")
    assert root.findtext("defaults/page-layout/page-width") < root.findtext("defaults/page-layout/page-height")
    assert root.findtext("work/work-title") == "Band"
    times = {(time.findtext("beats"), time.findtext("beat-type")) for time in root.iter("time")}
    assert times == {("4", "4")}
    piano = next(part for part, entry in zip(root.findall("part"), root.iter("score-part"), strict=True)
                 if entry.findtext("part-name") == "Piano")
    assert piano.findtext("measure/attributes/staves") == "2"
    tempos = [(measure.get("number"), sound.get("tempo")) for measure in root.find("part").findall("measure")
              for sound in measure.iter("sound") if sound.get("tempo")]
    assert tempos == [("1", "120")]  # the playback tempo of steady beats: one, at the start


def test_percussion_notes_point_to_instruments_with_their_general_midi_keys(band, tmp_path):
    written, = export(band, tmp_path / "out", tracks=("drums",))
    root = ElementTree.parse(written).getroot()
    keys = {midi.get("id"): int(midi.findtext("midi-unpitched")) for midi in root.iter("midi-instrument")}
    channels = {midi.findtext("midi-channel") for midi in root.iter("midi-instrument")}
    assert channels == {"10"}
    used = {element.get("id") for element in root.iter("instrument")}
    assert used and used <= set(keys)
    assert {36 + 1, 38 + 1, 70 + 1, 56 + 1} <= set(keys.values())  # kick, snare, maracas, cowbell (1-based)
    lines = [details.findtext("staff-lines") for details in root.iter("staff-details")]
    assert "1" in lines
    assert b"midi-unpitched" not in engraving_copy(written.read_bytes())


def test_a_part_for_another_instrument_is_written_transposed_in_its_own_file(band, tmp_path, schema):
    written = export(band, tmp_path / "out", tracks=("guitar",), is_full_score=False, is_part_files=True,
                     parts_container=CONTAINER_FOLDER, targets={"guitar": "trumpet-bb"},
                     part_names={"guitar": "Trumpet"}, labels={"parts": "Parts"})
    assert [path.relative_to(tmp_path / "out").as_posix() for path in written] == [
        "Band - Parts/Band - Trumpet.musicxml"]
    schema.assert_valid(written[0])
    root = ElementTree.parse(written[0]).getroot()
    assert root.findtext("part/measure/attributes/transpose/chromatic") == "-2"
    assert root.findtext("part-list/score-part/score-instrument/instrument-sound") == "brass.trumpet.bflat"
    first = root.find("part/measure/note/pitch")
    assert (first.findtext("step"), first.findtext("alter")) == ("F", "1")  # E sounds, F# is written


def test_a_guitar_part_with_tablature_adds_a_tab_staff(band, tmp_path, schema):
    written, = export(band, tmp_path / "out", tracks=("guitar",), tablature=("guitar",))
    schema.assert_valid(written)
    root = ElementTree.parse(written).getroot()
    assert root.findtext("part/measure/attributes/staves") == "2"
    assert root.find("part/measure/attributes/clef[@number='2']").findtext("sign") == "TAB"
    frets = {(technical.findtext("string"), technical.findtext("fret")) for technical in root.iter("technical")}
    assert frets == {("1", "0")}  # E4 on the open high string


def test_staff_names_and_abbreviations_follow_the_names_the_app_passes(band, tmp_path):
    """The app passes every name as the track list shows it (parts and percussion lanes) in the person's language;
    the abbreviations are cut from those names."""
    labels = {"lane:shakers": "Shakers o pandereta", "lane:snare": "Redoblante", "lane:kick": "Bombo"}
    written, = export(band, tmp_path / "out", part_names={"guitar": "Guitarra", "drums": "Percusión"}, labels=labels)
    root = ElementTree.parse(written).getroot()
    named = {entry.findtext("part-name"): entry.findtext("part-abbreviation") for entry in root.iter("score-part")}
    assert {"Shakers o pandereta", "Redoblante", "Bombo", "Guitarra"} <= set(named)
    assert named["Guitarra"] == "Guit." and named["Redoblante"] == "Red."
    assert "Shakers or tambourine" not in named


def test_a_note_held_under_a_moving_line_is_written_as_a_second_voice_with_its_tablature(band, tmp_path, schema):
    write_track(band, "guitar", "guitar", [note(40, 0, 2.5), *[note(64 + step, step, 1) for step in range(4)]])
    written, = export(band, tmp_path / "out", tracks=("guitar",), tablature=("guitar",))
    schema.assert_valid(written)
    first = ElementTree.parse(written).getroot().find("part/measure")
    voices = [(each.findtext("staff"), each.findtext("voice")) for each in first.findall("note")]
    assert {("1", "1"), ("1", "2"), ("2", "5"), ("2", "6")} <= set(voices)
    assert len(first.findall("backup")) == 3
    lower_rests = [each for each in first.findall("note")
                   if each.findtext("voice") == "2" and each.find("rest") is not None]
    assert lower_rests and all(each.get("print-object") == "no" for each in lower_rests)


def test_a_guitar_chord_takes_its_strings_from_the_top_and_the_tab_hides_stems_and_rests(band, tmp_path, schema):
    write_track(band, "guitar", "guitar", [note(pitch, 0, 2) for pitch in (52, 59, 64, 68)])
    written, = export(band, tmp_path / "out", tracks=("guitar",), tablature=("guitar",))
    schema.assert_valid(written)
    tab = [each for each in ElementTree.parse(written).getroot().iter("note") if each.findtext("staff") == "2"]
    places = sorted((int(each.findtext("notations/technical/string")), int(each.findtext("notations/technical/fret")))
                    for each in tab if each.find("pitch") is not None)
    assert places == [(1, 4), (2, 5), (3, 4), (4, 2)]  # E major on the lowest frets, never fret 16
    assert all(each.findtext("stem") == "none" for each in tab if each.find("pitch") is not None)
    assert all(each.get("print-object") == "no" for each in tab if each.find("rest") is not None)


def test_chord_symbols_are_spelled_in_the_work_key(band, tmp_path):
    band.chords_file.parent.mkdir(parents=True, exist_ok=True)
    write_chords_file(band.chords_file, ChordsDocument("C# minor", 440.0, [
        ChordSegment(0.0, 2.0, "Dbm", 1, None, "m"), ChordSegment(2.0, 4.0, "Ab7/Eb", 8, 3, "7")]))
    grid = export_cli.bar_grid(band, [{"start": 0.0, "end": 30.0, "pitch": 60}])
    marks = export_cli.chord_marks(band, grid, None, export_cli.find_key("C# minor"))
    assert [symbol for _, symbol in marks] == ["C#m", "G#7/D#"]


def test_a_glide_is_exported_as_a_glissando_and_the_score_stays_valid(band, tmp_path, schema):
    # The bass glides from E2 up to A2 at the end of its first note.
    glide = {"start": 0.3, "end": 0.5, "from": 40, "to": 45, "step": 0.1, "cents": [0, 250, 500]}
    write_track(band, "bass", "bass-4-string", [{**note(40, 0, 1), "glide": glide}, note(45, 1, 1), note(43, 2, 1)])
    written, = export(band, tmp_path / "out", tracks=("bass",))
    schema.assert_valid(written)
    marks = [(mark.get("type"), each.findtext("pitch/step") + each.findtext("pitch/octave"))
             for each in ElementTree.parse(written).getroot().iter("note")
             for mark in each.findall("notations/glissando")]
    assert marks == [("start", "E2"), ("stop", "A2")]
