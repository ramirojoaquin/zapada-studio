"""What Sensitivity and Engine show for each part (zapada.app.viewers.note_choice_options.read_note_choice_state) and
the engine a transcribe-track job runs with (zapada.transcription.track_notes.requested_engine)."""
from __future__ import annotations

from test_note_choices import bass_work, transcribe

from zapada.app.i18n import install_language
from zapada.app.viewers.note_choice_options import EngineOption, engine_label, read_note_choice_state, sensitivity_text
from zapada.transcription.note_choices import apply_note_choice
from zapada.transcription.track_notes import read_tracks_manifest, record_track, requested_engine
from zapada.works.parts import Part


def bass_part(instrument: str = "bass-4-string", has_notes: bool = True) -> Part:
    return Part(track="bass", suggested_instrument=instrument, instrument=instrument, notes_source="track-bass",
                has_notes=has_notes, reason="", stage="transcribe-track")


def test_a_transcribed_part_offers_its_engines_with_the_recommended_one_marked(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    apply_note_choice(paths, "bass", "swift-f0", -3)
    state = read_note_choice_state(paths, bass_part(), is_transcribing=False)
    assert state.is_adjustable and state.engine == "swift-f0" and state.sensitivity == -3
    assert state.notes_source == "track-bass"
    assert state.engines == (EngineOption("swift-f0", True, True), EngineOption("basic-pitch", False, False),
                             EngineOption("transkun", False, False))


def test_a_part_without_controls_has_no_state(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    assert read_note_choice_state(paths, None, False) is None
    assert read_note_choice_state(paths, bass_part(has_notes=False), False) is None
    drums = Part(track="drums", suggested_instrument="drum-kit", instrument="drum-kit", notes_source="track-drums",
                 has_notes=True, reason="", stage="transcribe-track")
    assert read_note_choice_state(paths, drums, False) is None
    piano = Part(track="piano", suggested_instrument="piano", instrument="piano", notes_source="piano-stem",
                 has_notes=True,
                 reason="", stage="piano-stem")
    assert read_note_choice_state(paths, piano, False) is None


def test_an_entry_without_candidates_or_another_sheet_cannot_be_adjusted(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    entry = read_tracks_manifest(paths)["tracks"]["bass"]
    # Another profile chosen in the Part menu that has not been transcribed yet: the recommendation is that of the new
    # profile.
    other = read_note_choice_state(paths, bass_part("fretless-bass"), False)
    assert not other.is_adjustable and not any(option.is_transcribed for option in other.engines)
    bare = {key: value for key, value in entry.items() if key not in ("candidates", "recommended_engine",
                                                                       "sensitivity")}
    record_track(paths, "bass", bare)
    state = read_note_choice_state(paths, bass_part(), True)
    assert not state.is_adjustable and state.is_transcribing and state.sensitivity == 0
    assert [option.engine for option in state.engines if option.is_recommended] == ["swift-f0"]


def test_engine_labels_and_sensitivity_texts(qapp):
    install_language("en")
    assert engine_label(EngineOption("swift-f0", True, True)) == "SwiftF0 (recommended)"
    assert engine_label(EngineOption("transkun", False, False)) == "Transkun (transcribe)"
    assert engine_label(EngineOption("basic-pitch", True, False)) == "Basic Pitch"
    install_language("es")
    assert engine_label(EngineOption("swift-f0", True, True)) == "SwiftF0 (recomendado)"
    install_language("en")
    assert [sensitivity_text(value) for value in (-3, 0, 2)] == ["-3", "0", "+2"]


def test_the_engine_of_a_job_is_the_requested_one_or_the_recommended_for_its_sheet():
    base = ["transcribe-track", "/work", "--track", "bass", "--instrument", "bass-4-string"]
    assert requested_engine(base) == "swift-f0"
    assert requested_engine([*base, "--engine", "transkun"]) == "transkun"
    assert requested_engine(["transcribe-track", "/work", "--track", "guitar", "--instrument", "guitar"]) == \
        "basic-pitch"
    assert requested_engine(["transcribe-track", "/work", "--track", "x", "--instrument", "no-such-sheet"]) is None
