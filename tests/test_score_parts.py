"""Parts of the full score: score order, clef and transposition per family, and which files the `score` step
depends on."""
import json
import os

import pytest
from test_parts import BAND, make_work

from zapada.instruments.catalog import load_catalog
from zapada.score.score_parts import (
    SCORE_FAMILY_ORDER,
    STAFF_GRAND,
    STAFF_PERCUSSION,
    STAFF_SINGLE,
    ClefSpec,
    build_score_part,
    clef_for,
    number_repeated_names,
    order_key,
    score_family,
    select_score_parts,
    split_transposition,
)
from zapada.transcription.track_notes import record_track
from zapada.works import pipeline
from zapada.works.work import WorkPaths


def instrument(identifier: str):
    return load_catalog().get(identifier)


def write_track(paths: WorkPaths, track: str, instrument_id: str | None, source: str | None = None) -> None:
    paths.midi_dir.mkdir(parents=True, exist_ok=True)
    notes = {"version": 1, "notes": [{"pitch": 60, "start": 0.0, "end": 0.5, "velocity": 80}]}
    paths.notes_file(source or f"track-{track}").write_text(json.dumps(notes), encoding="utf-8")
    if source is None:
        record_track(paths, track, {"instrument": instrument_id})


def test_families_follow_the_score_order():
    ids = ["violin", "bass-4-string", "guitar", "piano", "tenor", "drum-kit", "trumpet-bb", "flute",
           "diatonic-harmonica"]
    ranked = sorted(ids, key=lambda identifier: order_key(instrument(identifier), identifier))
    assert ranked == ["flute", "diatonic-harmonica", "trumpet-bb", "drum-kit", "tenor", "piano", "guitar",
                      "bass-4-string", "violin"]
    assert [score_family(instrument(identifier))
            for identifier in ("guitar", "bass-4-string", "diatonic-harmonica")] == [
        "plucked", "bass", "woodwind"]
    assert set(map(score_family, load_catalog().instruments)) <= set(SCORE_FAMILY_ORDER)


def test_pitched_percussion_comes_before_the_drum_kit():
    assert order_key(instrument("vibraphone"), "a") < order_key(instrument("drum-kit"), "a")


@pytest.mark.parametrize("identifier, expected", [
    ("guitar", ClefSpec("G", 2, -1)),
    ("bass-4-string", ClefSpec("F", 4, -1)),
    ("double-bass", ClefSpec("F", 4, -1)),
    ("tenor", ClefSpec("G", 2, -1)),
    ("soprano", ClefSpec("G", 2, 0)),
    ("piano", ClefSpec("G", 2, 0)),
    ("flute", ClefSpec("G", 2, 0)),
    ("viola", ClefSpec("C", 3, 0)),
    ("cello", ClefSpec("F", 4, 0)),
    ("tuba", ClefSpec("F", 4, 0)),
    ("drum-kit", ClefSpec("percussion", 2, 0)),
    ("piccolo", ClefSpec("G", 2, 1)),
    ("glockenspiel", ClefSpec("G", 2, 2)),
])
def test_each_family_gets_its_clef(identifier, expected):
    assert clef_for(instrument(identifier)) == expected


def test_a_chromatic_transposition_is_written_in_its_own_key_not_in_the_clef():
    clarinet = build_score_part("other/clarinet", "track-other-clarinet", "Clarinet", instrument("clarinet-bb"))
    assert (clarinet.transposition, clarinet.clef) == (-2, ClefSpec("G", 2, 0))
    tenor_sax = build_score_part("other/sax", "track-other-sax", "Tenor saxophone", instrument("tenor-sax"))
    assert (tenor_sax.transposition, tenor_sax.clef.octave_change) == (-14, 0)
    guitar = build_score_part("guitar", "track-guitar", "Guitar", instrument("guitar"))
    assert (guitar.transposition, guitar.clef.octave_change) == (0, -1)


def test_transposition_splits_into_octaves_and_semitones():
    assert [split_transposition(value) for value in (0, -12, 12, 24, -2, -14, -21)] == [
        (0, 0), (-1, 0), (1, 0), (2, 0), (0, -2), (-1, -2), (-1, -9)]


def test_staff_kinds():
    kinds = {identifier: build_score_part("t", "s", identifier, instrument(identifier)).staff
             for identifier in ("piano", "organ", "melodica", "guitar", "drum-kit")}
    assert kinds == {"piano": STAFF_GRAND, "organ": STAFF_GRAND, "melodica": STAFF_SINGLE, "guitar": STAFF_SINGLE,
                     "drum-kit": STAFF_PERCUSSION}


def test_a_band_gets_one_part_per_transcribed_track_in_score_order(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_track(paths, "bass", "bass-4-string")
    write_track(paths, "drums", "drum-kit")
    write_track(paths, "guitar", "guitar")
    write_track(paths, "lead_vocals", "tenor")
    write_track(paths, "piano", "piano", source="piano-stem")
    parts = select_score_parts(paths)
    assert [part.track for part in parts] == ["drums", "lead_vocals", "piano", "guitar", "bass"]
    assert [part.source for part in parts] == ["track-drums", "track-lead_vocals", "piano-stem", "track-guitar",
                                               "track-bass"]
    assert [part.has_lyrics for part in parts] == [False, True, False, False, False]


def test_silent_and_noteless_tracks_are_left_out(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_track(paths, "bass", "bass-4-string")
    write_track(paths, "other", None)
    assert [part.track for part in select_score_parts(paths)] == ["bass"]


def test_two_parts_with_the_same_name_are_numbered():
    guitar = load_catalog().get("guitar")
    parts = [build_score_part(track, f"track-{track}", "Guitar", guitar) for track in ("guitar", "other/guitar")]
    assert [part.name for part in number_repeated_names(parts)] == ["Guitar 1", "Guitar 2"]


def test_the_parts_take_the_names_of_the_track_tree_and_an_unknown_instrument_has_no_sheet(tmp_path):
    paths = make_work(tmp_path, {**BAND, "other": -30.0})
    write_track(paths, "guitar", "guitar")
    write_track(paths, "other", None)
    parts = {part.track: part for part in select_score_parts(paths)}
    assert (parts["guitar"].name, parts["other"].name) == ("Guitar", "Unidentified instruments")
    assert (parts["other"].instrument, parts["other"].family, parts["other"].staff) == ("", "generic", "single")


def test_a_work_without_tracks_keeps_a_single_piano_part(tmp_path):
    paths = WorkPaths(tmp_path)
    paths.midi_dir.mkdir(parents=True)
    paths.notes_file("midi").write_text("{}", encoding="utf-8")
    [part] = select_score_parts(paths)
    assert (part.track, part.source, part.staff, part.clef) == ("piano", "midi", STAFF_GRAND, ClefSpec("G", 2, 0))


def test_score_files_depend_on_every_transcribed_track(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_track(paths, "bass", "bass-4-string")
    write_track(paths, "piano", "piano", source="piano-stem")
    paths.midi_dir.joinpath("track-bass.hands.json").write_text("{}", encoding="utf-8")
    outputs, inputs = pipeline.stage_files(paths, "score")
    assert [path.name for path in outputs] == ["piano-stem.musicxml", "piano-stem.pdf", "piano-stem.tempo.json"]
    names = [path.name for path in inputs]
    assert {"piano-stem.notes.json", "piano-stem.hands.json", "track-bass.notes.json", "track-bass.hands.json",
            "lyrics.json"} <= set(names)


def test_retranscribing_a_track_makes_the_score_outdated(tmp_path):
    paths = make_work(tmp_path, BAND)
    write_track(paths, "piano", "piano", source="piano-stem")
    write_track(paths, "bass", "bass-4-string")
    outputs, _ = pipeline.stage_files(paths, "score")
    paths.score_dir.mkdir(parents=True)
    bass_notes = paths.notes_file("track-bass")
    built_at = bass_notes.stat().st_mtime + 100
    for output in outputs:
        output.write_text("x", encoding="utf-8")
        os.utime(output, (built_at, built_at))
    for notes in paths.midi_dir.glob("*.notes.json"):
        os.utime(notes, (built_at - 50, built_at - 50))
    assert pipeline.derive_stage_state(paths, "score").status == pipeline.StageStatus.DONE
    os.utime(bass_notes, (built_at + 50, built_at + 50))
    state = pipeline.derive_stage_state(paths, "score")
    assert state.status == pipeline.StageStatus.OUTDATED
    assert state.newer_input == bass_notes
