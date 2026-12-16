"""Renaming a track, without clicks: the `track_names` block of work.json, the suggestions of the editor (in English
and Spanish, with and without accents), the name and icon of the node, the sheet, viewer and MIDI sound of the part,
and the transcription outdated (never redone by itself) when the new instrument is transcribed by another engine."""
from __future__ import annotations

import io
import json

import pytest
from test_tracks_transcription import AUDIBLE, fake_engines, make_separated_work  # noqa: F401

from zapada.app.i18n import install_language
from zapada.app.ui.data_names import instrument_name
from zapada.app.ui.track_visuals import node_icon, track_caption, track_label
from zapada.app.viewers.viewer_catalog import native_viewer, viewer_instrument
from zapada.audio.instrument_sounds import instrument_sound
from zapada.audio.part_audio import list_note_parts
from zapada.audio.track_tree import (
    NameKind,
    NodeName,
    TrackNode,
    _renamed,
    build_track_tree,
    find_node,
    read_work_tracks,
)
from zapada.progress import ProgressReporter
from zapada.separation.stems import StemEntry, StemsManifest
from zapada.transcription import tracks_transcription
from zapada.transcription.section_split import LINE_SEPARATOR
from zapada.works import pipeline
from zapada.works.media import MediaKind
from zapada.works.parts import available_parts
from zapada.works.step_versions import plan_reprocess_sections, record_step_run
from zapada.works.track_names import (
    TRACK_NAMES_KEY,
    TrackName,
    exact_instrument,
    parse_track_names,
    read_track_names,
    record_track_name,
    renameable_instruments,
    suggest_instruments,
)
from zapada.works.work import read_work_document

CONGAS = TrackName("Congas", "congas")
FLUTE = TrackName("Flute", "flute")


@pytest.fixture
def language():
    yield install_language
    install_language("en")


def shown_names() -> list[tuple[str, str]]:
    return [(instrument_id, instrument_name(instrument_id, name))
            for instrument_id, name, _family in renameable_instruments()]


# --- work.json --------------------------------------------------------------------------------------------------

def test_the_name_is_stored_in_work_json_and_restoring_removes_it(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    title = read_work_document(paths)["title"]
    record_track_name(paths, "bass", CONGAS)
    record_track_name(paths, "guitar", TrackName("Shaker de semillas"))
    document = read_work_document(paths)
    assert document[TRACK_NAMES_KEY] == {"bass": {"name": "Congas", "instrument": "congas"},
                                         "guitar": {"name": "Shaker de semillas", "instrument": None}}
    assert document["title"] == title
    assert read_track_names(paths) == {"bass": CONGAS, "guitar": TrackName("Shaker de semillas")}
    record_track_name(paths, "bass", None)
    assert read_track_names(paths) == {"guitar": TrackName("Shaker de semillas")}
    record_track_name(paths, "guitar", None)
    assert TRACK_NAMES_KEY not in read_work_document(paths)


def test_the_separation_files_are_never_rewritten(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE})
    before = {path: path.read_bytes() for path in (paths.stems_manifest_file, paths.curation_file)}
    record_track_name(paths, "bass", CONGAS)
    assert {path: path.read_bytes() for path in before} == before


def test_a_broken_entry_is_skipped_and_an_unknown_instrument_keeps_only_its_text():
    names = parse_track_names({TRACK_NAMES_KEY: {
        "bass": {"name": "  Congas  ", "instrument": "congas"}, "guitar": {"name": ""}, "piano": "Organ",
        "drums": {"name": "Tabla", "instrument": "tabla"}, "vocals": {"name": "Staff", "instrument": "staff"}}})
    assert names == {"bass": CONGAS, "drums": TrackName("Tabla"), "vocals": TrackName("Staff")}
    assert parse_track_names({TRACK_NAMES_KEY: ["bass"]}) == {}
    assert parse_track_names({}) == {}


# --- Suggestions ------------------------------------------------------------------------------------------------

def test_every_catalog_instrument_but_the_notation_sheets_is_offered():
    offered = {instrument_id for instrument_id, _, _ in renameable_instruments()}
    assert {"congas", "flute", "bass-4-string", "choir", "drum-kit", "percussion", "harp"} <= offered
    assert not offered & {"staff", "tablature", "roll"}


def test_suggestions_in_english_match_anywhere_and_put_the_start_first(language):
    language("en")
    names = shown_names()
    assert suggest_instruments("sax", names)[:4] == ("alto-sax", "baritone-sax", "soprano-sax", "tenor-sax")
    assert "bass-clarinet" in suggest_instruments("clarinet", names)
    assert suggest_instruments("CONGA", names) == ("congas",)
    assert suggest_instruments("  ", names) == ()
    assert suggest_instruments("xyz", names) == ()


def test_suggestions_in_spanish_ignore_accents_both_ways(language):
    language("es")
    names = shown_names()
    assert suggest_instruments("violin", names) == ("violin",)
    assert suggest_instruments("VIOLÍN", names) == ("violin",)
    assert "bandoneon" in suggest_instruments("bandoneon", names)
    assert "bongos" in suggest_instruments("bongo", names)
    # Anywhere in the name: "Saxo alto" and "Flauta contralto" hold "alto".
    found = suggest_instruments("alto", names)
    assert {"alto-sax", "alto-flute", "contralto"} <= set(found)
    assert exact_instrument("cajon peruano", names) == "cajon"
    assert exact_instrument("Cajón", names) is None


# --- Tree -------------------------------------------------------------------------------------------------------

def manifest(*names: str) -> StemsManifest:
    return StemsManifest(44100, [StemEntry(name, f"{name}.flac", "model", -20.0) for name in names])


def test_a_renamed_track_takes_the_catalog_name_or_the_typed_one(qapp, language):
    tree = build_track_tree(manifest("bass", "guitar", "piano"), track_names={
        "bass": CONGAS, "guitar": TrackName("Guitarra de Pedro"), "missing": FLUTE})
    bass, guitar, piano = (find_node(tree, track) for track in ("bass", "guitar", "piano"))
    assert bass.name == NodeName(NameKind.CATALOG, "congas", "Congas") and bass.chosen_instrument == "congas"
    assert guitar.name == NodeName(NameKind.TYPED, "guitar", "Guitarra de Pedro") and guitar.chosen_instrument is None
    assert piano.renamed is None
    language("es")
    assert (track_label(bass), track_label(guitar), track_label(piano)) == ("Congas", "Guitarra de Pedro", "Piano")
    language("en")
    flute = build_track_tree(manifest("bass"), track_names={"bass": FLUTE})[0]
    assert track_label(flute) == "Flute" and track_caption(flute) == ""
    assert not node_icon(flute).isNull()


def test_the_lines_of_a_renamed_section_take_its_new_name():
    section = TrackNode("other/brass", name=NodeName(NameKind.HEAD, "brass", "Brass"),
                        children=tuple(TrackNode(f"other/brass{LINE_SEPARATOR}{number}", line=number,
                                                 name=NodeName(NameKind.LINE, f"other/brass{LINE_SEPARATOR}{number}",
                                                               f"Brass {number}", number,
                                                               NodeName(NameKind.HEAD, "brass", "Brass")))
                                       for number in (1, 2)))
    renamed = _renamed(section, {"other/brass": TrackName("Trumpet in B flat", "trumpet-bb"),
                                 f"other/brass{LINE_SEPARATOR}2": TrackName("Solo")})
    first, second = renamed.children
    assert first.name.english == "Trumpet in B flat 1"
    assert track_label(first) == f"{instrument_name('trumpet-bb')} 1"
    assert track_label(second) == "Solo"


# --- Part: sheet, viewer and sound ------------------------------------------------------------------------------

def part_of(paths, track: str):
    return next(part for part in available_parts(paths.root, with_groups=True) if part.track == track)


def test_a_catalog_instrument_sets_the_sheet_and_the_viewer(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    assert part_of(paths, "bass").instrument == "bass-4-string"
    record_track_name(paths, "bass", FLUTE)
    flute = part_of(paths, "bass")
    assert (flute.instrument, flute.suggested_instrument) == ("flute", "flute")
    assert native_viewer(viewer_instrument(flute)) == native_viewer("flute")
    record_track_name(paths, "bass", CONGAS)
    congas = part_of(paths, "bass")
    # A single unpitched percussion instrument is transcribed and read as percussion, every sound in its lane.
    assert congas.instrument == "percussion"
    assert native_viewer(viewer_instrument(congas)) == native_viewer("percussion")
    assert native_viewer("percussion") != native_viewer("flute")
    assert find_node(read_work_tracks(paths.root).tree, "bass").chosen_instrument == "congas"


def test_a_typed_name_changes_only_the_text(tmp_path):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    record_track_name(paths, "bass", TrackName("El bajo de Juan"))
    part = part_of(paths, "bass")
    assert (part.instrument, track_label(part)) == ("bass-4-string", "El bajo de Juan")


def test_restoring_the_name_gives_back_the_sheet(tmp_path, fake_engines):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    record_track_name(paths, "bass", FLUTE)
    record_track_name(paths, "bass", None)
    assert part_of(paths, "bass").instrument == "bass-4-string"


def test_the_midi_sound_follows_the_chosen_instrument(tmp_path, fake_engines):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    sounds = {part.track: instrument_sound(part.sound_id or part.instrument, part.family)
              for part in list_note_parts(paths.root)}
    assert sounds["bass"] == instrument_sound("bass-4-string")
    record_track_name(paths, "bass", FLUTE)
    sounds = {part.track: instrument_sound(part.sound_id or part.instrument, part.family)
              for part in list_note_parts(paths.root)}
    assert sounds["bass"] == instrument_sound("flute") != instrument_sound("bass-4-string")
    assert sounds["guitar"] == instrument_sound("guitar")


# --- Transcription outdated -------------------------------------------------------------------------------------

def transcription_state(paths):
    return pipeline.derive_stage_state(paths, "transcribe-tracks")


def test_an_instrument_of_another_engine_outdates_the_notes_and_the_reprocess_notice_counts_them(
        tmp_path, fake_engines):
    engine, _piano_runs = fake_engines
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    assert tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO())) == {}
    assert record_step_run(paths.root, "transcribe-tracks", 0.0)
    assert transcription_state(paths).status == pipeline.StageStatus.DONE
    required = plan_reprocess_sections(paths, MediaKind.VIDEO, set()).required
    assert "transcribe-tracks" not in required
    # The cello is transcribed by SwiftF0, like the bass: nothing to redo.
    record_track_name(paths, "bass", TrackName("Cello", "cello"))
    assert transcription_state(paths).status == pipeline.StageStatus.DONE
    # The congas are percussion: the notes of the bass were made for pitches.
    calls = len(engine.calls)
    record_track_name(paths, "bass", CONGAS)
    assert len(engine.calls) == calls
    state = transcription_state(paths)
    assert state.status == pipeline.StageStatus.OUTDATED
    assert state.outdated_reason == pipeline.OUTDATED_TRACK_INSTRUMENT
    assert state.newer_input == paths.notes_file("track-bass")
    assert set(plan_reprocess_sections(paths, MediaKind.VIDEO, set()).required) == {*required, "transcribe-tracks"}
    # A run redoes only that part, with the percussion engine.
    pending = tracks_transcription.select_pending_jobs(paths)
    assert [(job.key, job.engine) for job in pending] == [("bass", "percussion-hits")]


def test_giving_back_the_own_name_outdates_notes_made_for_the_other_kind(tmp_path, fake_engines):
    paths = make_separated_work(tmp_path / "work", {"bass": AUDIBLE, "guitar": AUDIBLE})
    tracks_transcription.transcribe_tracks(paths.root, ProgressReporter(io.StringIO()))
    record_track_name(paths, "bass", CONGAS)
    # As if the person had redone them as congas.
    manifest = json.loads(paths.tracks_manifest_file.read_text(encoding="utf-8"))
    manifest["tracks"]["bass"]["instrument"] = "percussion"
    paths.tracks_manifest_file.write_text(json.dumps(manifest), encoding="utf-8")
    assert transcription_state(paths).status == pipeline.StageStatus.DONE
    record_track_name(paths, "bass", None)
    assert transcription_state(paths).outdated_reason == pipeline.OUTDATED_TRACK_INSTRUMENT
