"""What Sensitivity and Engine show for each part (zapada.app.viewers.note_choice_options.read_note_choice_state) and
the engine a transcribe-track job runs with (zapada.transcription.track_notes.requested_engine)."""
from __future__ import annotations

from test_note_choices import bass_work, transcribe

from zapada.app.i18n import install_language
from zapada.app.viewers.note_choice_options import (
    EngineOption,
    automatic_label,
    engine_label,
    engine_tooltip,
    read_note_choice_state,
    sensitivity_text,
)
from zapada.transcription.note_choices import apply_note_choice
from zapada.transcription.track_notes import (
    ENGINE_CHOICE_USER,
    read_tracks_manifest,
    record_track,
    requested_engine,
    requested_engines,
)
from zapada.works.parts import Part


def bass_part(instrument: str = "bass-4-string", has_notes: bool = True) -> Part:
    return Part(track="bass", suggested_instrument=instrument, instrument=instrument, notes_source="track-bass",
                has_notes=has_notes, reason="", stage="transcribe-track")


def test_a_transcribed_part_offers_its_engines_with_the_automatic_one_marked_and_scored(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    state = read_note_choice_state(paths, bass_part(), is_transcribing=False)
    assert state.is_adjustable and state.is_automatic and state.engine == "swift-f0"
    assert state.notes_source == "track-bass"
    assert [(option.engine, option.is_transcribed, option.is_recommended) for option in state.engines] == [
        ("swift-f0", True, True), ("basic-pitch", True, False), ("transkun", False, False)]
    assert state.recommended.engine == "swift-f0"
    assert all(option.score is not None for option in state.engines[:2]) and state.engines[2].score is None
    apply_note_choice(paths, "bass", "basic-pitch", -3, ENGINE_CHOICE_USER)
    state = read_note_choice_state(paths, bass_part(), is_transcribing=False)
    assert state.engine == "basic-pitch" and not state.is_automatic and state.sensitivity == -3
    assert state.recommended.engine == "swift-f0"


def test_an_entry_written_before_the_automatic_choice_is_automatic_when_it_keeps_the_recommended_engine(tmp_path):
    paths = bass_work(tmp_path)
    transcribe(paths)
    entry = {key: value for key, value in read_tracks_manifest(paths)["tracks"]["bass"].items()
             if key not in ("engine_choice", "engine_scores")}
    record_track(paths, "bass", entry)
    assert read_note_choice_state(paths, bass_part(), False).is_automatic
    record_track(paths, "bass", {**entry, "engine": "basic-pitch"})
    state = read_note_choice_state(paths, bass_part(), False)
    assert not state.is_automatic and all(option.score is None for option in state.engines)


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


def test_engine_labels_tooltips_and_sensitivity_texts(qapp):
    install_language("en")
    assert automatic_label(EngineOption("swift-f0", True, True)) == "Automatic: SwiftF0"
    assert engine_label(EngineOption("swift-f0", True, True)) == "SwiftF0"
    assert engine_label(EngineOption("transkun", False, False)) == "Transkun (transcribe)"
    assert engine_label(EngineOption("basic-pitch", True, False)) == "Basic Pitch"
    assert engine_tooltip(EngineOption("basic-pitch", True, True, 0.838)) == \
        "Scores 84 of 100 against this track's audio"
    assert engine_tooltip(EngineOption("transkun", False, False)) == ""
    install_language("es")
    assert automatic_label(EngineOption("basic-pitch", True, True)) == "Automático: Basic Pitch"
    install_language("en")
    assert [sensitivity_text(value) for value in (-3, 0, 2)] == ["-3", "0", "+2"]


def test_the_engines_of_a_job_are_the_requested_one_or_the_candidates_of_its_sheet():
    base = ["transcribe-track", "/work", "--track", "bass", "--instrument", "bass-4-string"]
    assert requested_engine(base) == "swift-f0"
    assert requested_engines(base) == ("swift-f0", "basic-pitch")
    assert requested_engines([*base, "--engine", "transkun"]) == ("transkun",)
    assert requested_engine([*base, "--engine", "transkun"]) == "transkun"
    assert requested_engine(["transcribe-track", "/work", "--track", "guitar", "--instrument", "guitar"]) == \
        "basic-pitch"
    assert requested_engine(["transcribe-track", "/work", "--track", "x", "--instrument", "no-such-sheet"]) is None
